"""checkra1n 的用户态：Loader 服务、binpack 工具、USB SSH、Cydia（15 起见 patches/system 的 rootful / rootless bootstrap）。

checkra1n 0.12.4 的 binpack / ramdisk 资源来自 donors/checkra1n（由 tools/host/fetch_checkra1n.py 或 tools/setup.py 提取）。
初始化脚本 refract-init.sh 在开机时：加载 checkra1nd（Loader）；若存在 /.refract-cydia-pending（patches/lib/jailbreak/cydia 留下）则完成
Cydia 的 dpkg 配置并注册图标；跑 /etc/rc.d；生成 dropbear 主机密钥并在 127.0.0.1:44 启动 SSH（开关 ssh_usb_only 打开时带
`-s`：只认密钥）。主机端：`iproxy 2244 44`，再 `ssh -i state/<设备>/checkra1n-ssh/id_<alg> -p 2244 root@127.0.0.1`。
客户端密钥对在主机 state/<设备>/checkra1n-ssh/ 生成一次（私钥不进设备），公钥放在 System 的
/binpack/etc/refract-authorized_keys，开机时复制到 /var/root/.ssh/authorized_keys。
"""
import os
from pathlib import Path
import plistlib
import shutil
import subprocess

from core import target
from core.context import REPO
from core.iosbuild import build_macho
from core.patch import Patch
from patches.lib.jailbreak import cydia, ssh_access
from patches.lib.userland import macho_patch
from patches.lib.userland.dsc_derive.macho import is_macho

LABEL = "com.refract.checkra1n"
DAEMON = f"/System/Library/LaunchDaemons/{LABEL}.plist"
LOADER_DAEMON = "/Library/LaunchDaemons/com.apple.checkra1nd.plist"
INIT = """\
#!/binpack/bin/bash
export PATH=/binpack/usr/bin:/binpack/bin:/binpack/usr/sbin:/binpack/sbin:/usr/bin:/bin:/usr/sbin:/sbin
export HOME=/var/root
umask 077
mkdir -p /private/var/run /private/var/root
# 让 SpringBoard 显示 Cydia / Loader 这类非出厂系统应用。checkra1n 的 payload 在启动阶段打开这个开关，这里照做
/binpack/usr/bin/refract-show-apps || echo "refract: show-apps failed $?" &
/binpack/bin/launchctl load /Library/LaunchDaemons/com.apple.checkra1nd.plist
if [ -e /.refract-cydia-pending ]; then
    (
@CYDIA@            /binpack/usr/bin/uicache -p /Applications/Cydia.app >> /var/log/refract-cydia.log 2>&1 &&
            touch /.bootstrapped && rm -f /.refract-cydia-pending
    ) &
fi
@LOADER@# 越狱开机（照 checkra1n）：先跑 /etc/rc.d（tweak 注入器在这里挂进 launchd），再加载 /Library/LaunchDaemons；
# 本脚本 KeepAlive 会重跑，每次开机只做一次。refract.py boot --safe-mode（boot-args 带 refract_safe=1）时跳过
if [ ! -e /private/var/run/refract-jb-boot ]; then
    touch /private/var/run/refract-jb-boot
    if /binpack/usr/bin/refract-bootarg refract_safe=1; then
        echo 'refract: safe mode, skipping /etc/rc.d and /Library/LaunchDaemons'
    else
        for script in /etc/rc.d/*; do
            if [ -x "$script" ]; then "$script" || echo "refract: $script failed"; fi
        done
        /binpack/bin/launchctl load /Library/LaunchDaemons
    fi
fi
if [ ! -s /private/var/dropbear_rsa_host_key ]; then
    /binpack/usr/bin/dropbearkey -t rsa -f /private/var/dropbear_rsa_host_key || exit 1
fi
# root 公钥（开关 ssh_usb_only 打开时 dropbear 带 -s，只认密钥）：来自 System 上的 /binpack/etc/refract-authorized_keys
mkdir -p /private/var/root/.ssh
if [ -s /binpack/etc/refract-authorized_keys ]; then
    cat /binpack/etc/refract-authorized_keys > /private/var/root/.ssh/authorized_keys
fi
chown 0:0 /private/var/root /private/var/root/.ssh
chmod 700 /private/var/root/.ssh
[ -e /private/var/root/.ssh/authorized_keys ] && chown 0:0 /private/var/root/.ssh/authorized_keys &&     chmod 600 /private/var/root/.ssh/authorized_keys
exec /binpack/usr/sbin/dropbear -F -E @SSH_FLAGS@-p 127.0.0.1:44 -S /binpack/bin/bash -r /private/var/dropbear_rsa_host_key
"""


# 首次开机完成 Cydia 安装的命令
CYDIA = {
    "ios13": """\
        export PATH=/usr/bin:/bin:/usr/sbin:/sbin:$PATH
        sleep 30
        mount -uw /
        # Data 是独立卷，包里 /private/var 的内容不会进来，补 dpkg/apt 要用的；Cydia 以 mobile 运行，得能读。
        umask 022
        mkdir -p /private/var/lib/apt/lists/partial /private/var/lib/apt/periodic /private/var/lib/cydia
        mkdir -p /private/var/cache/apt/archives/partial /private/var/log/apt /private/var/log/dpkg /private/var/backups
        mkdir -p /private/var/mobile/Library/Caches/com.saurik.Cydia/lists
        chown -R mobile:mobile /private/var/mobile/Library/Caches/com.saurik.Cydia
        [ -e /private/var/lib/dpkg ] || ln -s /Library/dpkg /private/var/lib/dpkg
        # 先登记虚拟包 firmware，多数包依赖它
        /usr/libexec/firmware.sh > /var/log/refract-cydia.log 2>&1 &&
            /usr/bin/dpkg --configure -a >> /var/log/refract-cydia.log 2>&1 &&
""",
    "ios14": """\
        export PATH=/usr/bin:/bin:/usr/sbin:/sbin:$PATH
        sleep 30
        mount -uw /
        /usr/libexec/firmware.sh > /var/log/refract-cydia.log 2>&1 &&
            /usr/bin/dpkg --configure -a >> /var/log/refract-cydia.log 2>&1 &&
""",
}
# 14 的 Loader 图标要在首次开机时登记
LOADER_ICON = {"ios14": """\
if [ -d /Applications/loader.app ] && [ ! -e /private/var/.refract-loader-registered ]; then
    (
        sleep 30
        /binpack/usr/bin/uicache -p /Applications/loader.app >> /var/log/refract-checkra1n.log 2>&1 &&
            touch /private/var/.refract-loader-registered
    ) &
fi
"""}


def build_helper(source, helper, min_version, entitlements=None):
    """编译 source（相对仓库，写全路径才会算进补丁指纹）并 ad-hoc 签名。"""
    build_macho(Path(REPO) / source, helper, min_version=min_version, optimize="-Os")
    macho_patch.sign(helper, *macho_patch.SHA1_SHA256, *macho_patch.PAGE_4K,
                     entitlements=entitlements and Path(REPO) / entitlements)


def ssh_public_key(assets):
    """主机侧客户端密钥（state/<设备>/checkra1n-ssh/），只返回公钥文本；私钥留在主机。
    checkra1n 的 dropbear 不一定支持 ed25519，跟 15 rootful 一样按二进制里有没有 ssh-ed25519 选算法。"""
    raw = (Path(assets) / "overlay-files/usr/bin/dropbearmulti").read_bytes()
    alg = "ed25519" if b"ssh-ed25519" in raw else "rsa"
    keydir = Path(target.state_dir()) / "checkra1n-ssh"
    keydir.mkdir(parents=True, exist_ok=True)
    private = keydir / f"id_{alg}"
    if not private.exists():
        args = ["ssh-keygen", "-q", "-t", alg, "-N", "", "-C", "refract-checkra1n-client", "-f", str(private)]
        if alg == "rsa":
            args[4:4] = ["-b", "3072"]
        subprocess.run(args, check=True, capture_output=True)
    private.chmod(0o600)
    text = Path(str(private) + ".pub").read_text().strip()
    if len(text.split()) < 2 or "\n" in text:
        raise ValueError(f"bad SSH public key {private}.pub")
    return text + "\n"


def install_ssh_key(root, assets):
    dest = Path(root) / "binpack/etc/refract-authorized_keys"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(ssh_public_key(assets))
    dest.chmod(0o644)


def prepare(ctx):
    """准备要写进系统卷的目录树，返回 {"root": str, "machos": [str], "daemons": {str: dict}}。"""
    if hasattr(ctx, "_checkra1n_overlay"):
        return ctx._checkra1n_overlay
    version = ctx.t["version"]
    assets = Path(os.environ.get("REFRACT_CHECKRA1N_ASSETS", Path(ctx.src("checkra1n"))))
    root = Path(ctx.wk("checkra1n/rootfs"))
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True, exist_ok=True)
    shutil.copytree(assets / "overlay-files", root / "binpack", symlinks=True, dirs_exist_ok=True)
    shutil.copytree(assets / "ramdisk-files", root / "usr/local/share/checkra1n/ramdisk",
                    symlinks=True, dirs_exist_ok=True)
    if (assets / "loader.app").is_dir():
        shutil.copytree(assets / "loader.app", root / "Applications/loader.app", symlinks=True)
    script = root / "binpack/refract-init.sh"
    script.write_text(INIT.replace("@CYDIA@", CYDIA[version]).replace("@LOADER@", LOADER_ICON.get(version, ""))
                      .replace("@SSH_FLAGS@", "-s " if ssh_access.usb_only(ctx) else ""))
    script.chmod(0o755)
    install_ssh_key(root, assets)
    for source in ("patches/shared/rootfs/refract-bootarg.c", "patches/shared/rootfs/refract-show-apps.c"):
        build_helper(source, root / "binpack/usr/bin" / Path(source).stem, version.removeprefix("ios") + ".0")
    daemon = {
        "Label": LABEL,
        "ProgramArguments": ["/binpack/bin/bash", "--noprofile", "--norc", "/binpack/refract-init.sh"],
        "UserName": "root", "RunAtLoad": True, "KeepAlive": True,
        "ThrottleInterval": 10, "POSIXSpawnType": "Interactive",
        "StandardOutPath": "/var/log/refract-checkra1n.log",
        "StandardErrorPath": "/var/log/refract-checkra1n.log",
        "EnvironmentVariables": {"PATH": "/binpack/usr/bin:/binpack/bin:/usr/bin:/bin:/usr/sbin:/sbin"},
    }
    dest = root / DAEMON.lstrip("/")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(plistlib.dumps(daemon))
    loader = {
        "Label": "com.apple.checkra1nd",
        "Program": "/usr/local/share/checkra1n/ramdisk/payload",
        "ProgramArguments": ["checkra1nd"],
        "UserName": "root", "RunAtLoad": True, "KeepAlive": True,
        "ThrottleInterval": 10,
        "MachServices": {"com.apple.checkra1n.loaderd": True},
        "StandardOutPath": "/var/log/checkra1nd.log",
        "StandardErrorPath": "/var/log/checkra1nd.log",
        "EnvironmentVariables": {"PATH": "/binpack/usr/bin:/binpack/bin:/usr/bin:/bin:/usr/sbin:/sbin"},
    }
    loader_dest = root / LOADER_DAEMON.lstrip("/")
    loader_dest.parent.mkdir(parents=True, exist_ok=True)
    loader_dest.write_bytes(plistlib.dumps(loader))
    machos = [str(path) for path in sorted(root.rglob("*"))
              if not path.is_symlink() and path.is_file() and is_macho(path)]
    result = {"root": str(root), "machos": machos, "daemons": {DAEMON: daemon, LOADER_DAEMON: loader}}
    ctx._checkra1n_overlay = result
    return result


class Checkra1nBootstrap(Patch):
    id = "rootfs.checkra1n_bootstrap"
    layer = "rootfs"
    role = "overlay"
    versions = ("ios13", "ios14")
    feature = "checkra1n"
    requires = ("rootfs.base_stream", "rootfs.launchd_cache")
    settings = ssh_access.SETTINGS
    note = "checkra1n Loader、binpack 工具、USB SSH（端口 44）与 Cydia"

    def fetch(self, ctx):
        cydia.download()

    def signing_inputs(self, ctx):
        return {"paths": [*prepare(ctx)["machos"], *cydia.machos(ctx)]}

    def launchd_edit(self, ctx, cache):
        cache["LaunchDaemons"].update(prepare(ctx)["daemons"])

    def apply(self, ctx, art=None):
        ctx.ssh.mount(ctx.t["mounts"]["system_b"], "/mnt6")
        ctx.ssh.deploy_path(prepare(ctx)["root"], "/mnt6", uid=0, gid=0)
        cydia.install(ctx)
        ctx.ssh.sync()
