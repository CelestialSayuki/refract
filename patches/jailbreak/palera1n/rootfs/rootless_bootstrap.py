"""palera1n rootless bootstrap 部署（iOS 15 起共用，只动 Data）。各系统目录里的同名文件填用哪份上游清单。

把 procursus bootstrap-ssh 解到 Data 的 jb/（/var/jb ← /private/var/jb），生成本机 SSH 密钥对
（私钥 state/<设备>/rootless-ssh/id_ed25519；登录方式由开关 ssh_usb_only 决定，见 patches/jailbreak/common/ssh_access.py），
写入开机初始化脚本（每次开机经 /usr/libexec/refract-paleinfo 从内核导出 paleinfo）。开机任务用 launchd_edit 加进 launchd 的任务缓存。
"""
import io
import plistlib
import subprocess
import tarfile
import tempfile
from pathlib import Path

from core import target
from core.patch import Patch
from patches.jailbreak.common import ssh_access
from patches.lib.keys import keep_data
from patches.jailbreak.palera1n.rootfs import boot_job, openssh
from patches.jailbreak.palera1n.upstream import artifacts, sileo
from patches.system.ios16.rootfs.common import put

KEYDIR = Path(target.state_dir()) / "rootless-ssh"
# Data 卷上记“已解包”的目录。名字是历史遗留：改了的话，已装的设备保留数据重装时会把越狱环境连插件清掉重装
STATE = ".refract-ios16"
# ssh_usb_only 打开时用的 sshd 任务：只听 127.0.0.1:44、只认公钥（照 rootful 的 dropbear :44）。
# 上游 com.openssh.sshd（22、所有网卡、可密码）在 bootstrap-init.sh 里停用。
SSH_LABEL = "com.refract.sshd"
GUARD_LABEL = "com.refract.sshd-guard"
BOOT_LABEL = "com.refract.rootless-bootstrap"
LAUNCHCTL = "/var/jb/usr/bin/launchctl"


def _bootstrap_init_sh(pubkey_text, usb_only):
    return ("""\
#!/var/jb/bin/sh
# refract rootless 开机初始化——由 com.refract.rootless-bootstrap LaunchDaemon 调用
set -u
PATH=/var/jb/usr/bin:/var/jb/bin:/var/jb/usr/sbin:/var/jb/sbin:/usr/bin:/bin:/usr/sbin:/sbin
export PATH HOME=/var/jb/var/root TMPDIR=/var/tmp NO_PASSWORD_PROMPT=1

echo 'refract: bootstrap-init start'

# paleinfo：由内核 AMFI 私有调用 0x1000 实时导出（kslide 是本次开机的真值）；导出失败就不留文件，不伪造
mkdir -p /var/jb/.palera1n
rm -f /var/jb/.palera1n/paleinfo
if /usr/libexec/refract-paleinfo --export; then
    cp /private/var/run/refract-paleinfo /var/jb/.palera1n/paleinfo && chmod 600 /var/jb/.palera1n/paleinfo
else
    echo 'refract: paleinfo export failed'
fi

# 上游 prep_bootstrap.sh 只需跑一次（跑完会删掉自己）；去掉其中启动 openssh 的那行，
# sshd 由下面统一加载
if [ -f /var/jb/prep_bootstrap.sh ]; then
    echo 'refract: prep_bootstrap'
    ln -sf ../libexec/sudo/libsudo_util.0.dylib /var/jb/usr/lib/libsudo_util.0.dylib
    mkdir -p /var/jb/.refract
    sed 's|^/var/jb/Library/dpkg/info/openssh-server.extrainst_ install $|# refract: sshd loaded by bootstrap-init|' \\
        /var/jb/prep_bootstrap.sh > /var/jb/.refract/prep-bootstrap-deferred-ssh.sh
    /var/jb/bin/sh /var/jb/.refract/prep-bootstrap-deferred-ssh.sh || echo 'refract: prep_bootstrap failed (continuing)'
    rm -f /var/jb/prep_bootstrap.sh
fi

mkdir -p /var/jb/var/empty /var/jb/var/run /var/jb/var/log
chmod 0755 /var/jb/var/empty

# SSH 主机密钥
/var/jb/usr/bin/ssh-keygen -A

# root 授权密钥（每次确保最新）。对应私钥在主机 state/<设备>/ios16-ssh/id_ed25519
mkdir -p /var/jb/var/root/.ssh
printf '%s\\n' '""" + pubkey_text.strip() + """' > /var/jb/var/root/.ssh/authorized_keys
chown 0:0 /var/jb/var/root/.ssh /var/jb/var/root/.ssh/authorized_keys
chmod 700 /var/jb/var/root/.ssh
chmod 600 /var/jb/var/root/.ssh/authorized_keys

# sshd 权限分离用户
if ! /var/jb/usr/bin/grep -q '^sshd:' /var/jb/etc/master.passwd 2>/dev/null; then
    printf 'sshd:*:574:75::0:0:sshd:/var/jb/var/empty:/var/jb/usr/bin/false\\n' >> /var/jb/etc/master.passwd
    /var/jb/usr/sbin/pwd_mkdb -p /var/jb/etc/master.passwd
fi

# SSH 登录方式（开关 ssh_usb_only，见 patches/jailbreak/common/ssh_access.py）
SSH_USB_ONLY=@SSH_USB_ONLY@
LC=""" + LAUNCHCTL + """
mkdir -p /var/jb/.refract
if [ "$SSH_USB_ONLY" = 1 ]; then
    # root 不留已知口令：写入 13 位随机 crypt 字符（不对应任何可知密码，等同 15 rootful 的随机口令）。
    # 装过 alpine（/smx7MYTQIi2M）的在这里换掉
""" + openssh.RANDOM_PASSWORD + """    # 只听 127.0.0.1:44、只认密钥（照 rootful）。上游 com.openssh.sshd 在 22 端口听所有网卡、允许密码登录，
    # 停用并卸掉；主机经 USB 登录：iproxy 2244 44，再 ssh -i state/<设备>/rootless-ssh/id_ed25519 -p 2244 root@127.0.0.1
    "$LC" disable system/com.openssh.sshd 2>/dev/null || true
    "$LC" bootout system/com.openssh.sshd 2>/dev/null || true
    if ! "$LC" print system/""" + SSH_LABEL + """ >/dev/null 2>&1; then
        echo 'refract: loading loopback sshd'
        "$LC" bootstrap system """ + openssh.PLIST + """
    fi
    # 包升级会在本次开机期间把上游 sshd 重新拉起来，由守护任务再停掉
    if ! "$LC" print system/""" + GUARD_LABEL + """ >/dev/null 2>&1; then
        "$LC" bootstrap system """ + openssh.GUARD_PLIST + """ 2>/dev/null || true
    fi
else
    # root 密码 alpine（经典 DES 哈希）
    rm -f /var/jb/.refract/ssh-account-hardened
    if ! /var/jb/usr/bin/grep -q '^root:/smx7MYTQIi2M:' /var/jb/etc/master.passwd; then
        /var/jb/usr/bin/sed -i 's|^root:[^:]*:|root:/smx7MYTQIi2M:|' /var/jb/etc/master.passwd
        /var/jb/usr/sbin/pwd_mkdb -p /var/jb/etc/master.passwd
    fi
    # 加载 OpenSSH daemon（端口 22）；enable 撤销 ssh_usb_only 打开时留下的 disable
    "$LC" enable system/com.openssh.sshd 2>/dev/null || true
    if ! "$LC" print system/com.openssh.sshd >/dev/null 2>&1; then
        echo 'refract: loading com.openssh.sshd'
        "$LC" bootstrap system /var/jb/Library/LaunchDaemons/com.openssh.sshd.plist
    fi
fi

# Sileo 与依赖：未装时离线安装一次
if ! dpkg-query -W -f='${Status}' org.coolstar.sileo 2>/dev/null | grep -q 'install ok installed'; then
    echo 'refract: installing offline debs'
    dpkg -i /var/jb/.refract/offline-debs/*.deb || echo 'refract: dpkg -i failed (continuing)'
    dpkg --configure -a || echo 'refract: dpkg --configure failed (continuing)'
fi
# 系统里没登记 Sileo 才登记（升级迁移、重建登记库都会丢）；已登记时重跑会让正在启动的 Sileo 崩
if [ -d /var/jb/Applications/Sileo.app ] && ! uicache -l 2>/dev/null | grep -q org.coolstar.SileoStore; then
    count=0
    while [ "$count" -lt 5 ]; do
        uicache -p /var/jb/Applications/Sileo.app && break
        count=$((count + 1))
        sleep 3
    done
fi

# 越狱开机：跑 rc.d、加载越狱 LaunchDaemons（palera1n 由 launchd hook 在开机早期做，这里由开机脚本补做）；
# refract.py boot --safe-mode（boot-args 带 refract_safe=1）时都跳过，sshd 照常（palera1n 安全模式也保留 sshd）
case " $(sysctl -n kern.bootargs 2>/dev/null) " in
*" refract_safe=1 "*)
    echo 'refract: safe mode, skipping rc.d and LaunchDaemons' ;;
*)
    for script in /var/jb/etc/rc.d/*; do
        if [ -x "$script" ]; then "$script" || echo "refract: $script failed"; fi
    done
    /var/jb/usr/bin/launchctl bootstrap system /var/jb/Library/LaunchDaemons || true
    # 整目录加载会把上游 com.openssh.sshd（22、所有网卡、密码）带起来，ssh_usb_only 打开时再卸掉
    if [ "$SSH_USB_ONLY" = 1 ]; then "$LC" bootout system/com.openssh.sshd 2>/dev/null || true; fi ;;
esac

echo 'refract: bootstrap-init done'
""").replace("@SSH_USB_ONLY@", "1" if usb_only else "0")


def _offline_debs(spec, out):
    """清单里的离线包；Sileo 一次性 ad-hoc 重签。"""
    out.mkdir(parents=True, exist_ok=True)
    deb, _ = sileo.prepare(out, spec["deb_sileo"], artifacts._zstd())
    return [artifacts.DOWNLOADS / spec[n]["filename"] for n in ("deb_keyring", "deb_krw", "deb_libxo")] + [Path(deb)]


def _upstream_tar(bootstrap):
    """上游成员路径是 ./var/jb/...；在内存里改名为 jb/... 后直接解到 Data 根目录。
    不在本机解压：普通用户落盘会把上游的 root 属主全变成本机 uid（属主/权限原样保留）。"""
    upstream = subprocess.run(["zstd", "-dc", str(bootstrap)], check=True, capture_output=True).stdout
    out = io.BytesIO()
    with tarfile.open(fileobj=io.BytesIO(upstream)) as src, \
            tarfile.open(fileobj=out, mode="w", format=tarfile.PAX_FORMAT) as dst:
        for member in src:
            name = member.name[2:] if member.name.startswith("./") else member.name
            if name != "var/jb" and not name.startswith("var/jb/"):
                continue
            member.name = name[len("var/"):]
            if member.islnk():
                link = member.linkname[2:] if member.linkname.startswith("./") else member.linkname
                member.linkname = link[len("var/"):]
            dst.addfile(member, src.extractfile(member) if member.isfile() else None)
    return out.getvalue()


def deploy(ctx, rd, mnt, sources):
    """mnt：Data 挂载点（已 protect 挂载、已初始化）。sources：用哪份上游清单。"""
    jb, state = f"{mnt}/jb", f"{mnt}/{STATE}"
    spec = artifacts.fetch(sources)
    debs = _offline_debs(spec, Path(ctx.wk("rootless")))
    private_key, public_key = ssh_access.client_key(KEYDIR, "ed25519", "refract-rootless")
    pubkey_text = public_key.read_text().strip()
    rd.sh(f"test -f {mnt}/.refract-{ctx.t['version']}-data")
    if rd.sh(f"test -f {state}/bootstrap-ssh-installed && echo yes || true").strip() != b"yes":
        rd.sh(f"umask 022 && mkdir -p {jb} && tar --numeric-owner -xpf - -C {mnt}", data=_upstream_tar(artifacts.DOWNLOADS / spec["bootstrap"]["filename"]),
              timeout=1800)
    # ramdisk 的 umask 是 0：不显式设，mkdir 建出 0777 目录。/var/jb 本身、etc/refract（root 运行的
    # bootstrap-init.sh）、.refract（root 加载的 sshd.plist、离线 deb）、.palera1n 都要 root:wheel 755，
    # 否则 mobile 用户就能换掉开机以 root 执行的内容。已存在的目录（上次部署留下的 0777）也一并改回。
    owned = " ".join(f"{jb}/{d}" for d in ("etc/refract", ".refract", ".refract/offline-debs", ".palera1n"))
    rd.sh(f"umask 022 && mkdir -p {owned} {jb}/var/root/.ssh && "
          f"/usr/sbin/chown 0:0 {jb} {owned} && chmod 755 {jb} {owned}")
    for deb in debs:
        put(rd, deb, f"{jb}/.refract/offline-debs/{deb.name}", 0o644)
    with tempfile.TemporaryDirectory() as tmp:
        files = {"init": (_bootstrap_init_sh(pubkey_text, ssh_access.usb_only(ctx)).encode(), f"{jb}/etc/refract/bootstrap-init.sh", 0o755),
                 "keys": ((pubkey_text + "\n").encode(), f"{jb}/var/root/.ssh/authorized_keys", 0o600),
                 "sshd": (plistlib.dumps(openssh.daemon(SSH_LABEL), fmt=plistlib.FMT_XML),
                          f"{mnt}/{openssh.PLIST[len('/var/'):]}", 0o644),
                 "guard_sh": (openssh.guard_script(LAUNCHCTL).encode(), f"{mnt}/{openssh.GUARD_SCRIPT[len('/var/'):]}", 0o755),
                 "guard": (plistlib.dumps(openssh.guard(GUARD_LABEL), fmt=plistlib.FMT_XML),
                           f"{mnt}/{openssh.GUARD_PLIST[len('/var/'):]}", 0o644)}
        for name, (data, dest, mode) in files.items():
            (Path(tmp) / name).write_bytes(data)
            put(rd, Path(tmp) / name, dest, mode)
    rd.sh(f"/usr/sbin/chown -R 0:0 {jb}/.refract {jb}/var/root/.ssh && chmod 700 {jb}/var/root/.ssh && "
          f"umask 022 && mkdir -p {state} && /usr/sbin/chown 0:0 {state} && chmod 755 {state} && "
          f"touch {state}/bootstrap-ssh-installed && sync")
    rd.sh(f"ls {jb}/usr/sbin/sshd {jb}/Library/LaunchDaemons/com.openssh.sshd.plist")
    return dict(private_key=str(private_key))


class RootlessBootstrap(Patch):
    """不写 id：各系统目录继承它，填 sources。"""
    layer = "rootfs"
    role = "finalize"
    feature = "rootless"
    settings = ssh_access.SETTINGS
    requires = ("rootfs.finish", "rootfs.launchd_cache")
    after = ("rootfs.finish", "rootfs.baseband_firmware")
    note = "bootstrap-ssh → /var/jb，OpenSSH + Sileo 首次开机安装"
    sources = None

    def fetch(self, ctx):
        artifacts.fetch()                   # tweak 注入要的 binpack 在这份里
        artifacts.fetch(self.sources)

    def launchd_edit(self, ctx, cache):
        boot_job.add(cache, BOOT_LABEL, ["/var/jb/bin/sh", "/var/jb/etc/refract/bootstrap-init.sh"], openssh.PATH, "/var/jb/var/root")

    def apply(self, ctx, art=None):
        ctx.installation.mount_data()
        mnt = ctx.data_mount
        # 没装完留下的 jb/ 按当时的保护级别建，不删掉重建还是写不进去
        ctx.ssh.sh(f"test -f {mnt}/{STATE}/bootstrap-ssh-installed || rm -rf {mnt}/jb")
        with keep_data.open_root(ctx):
            ctx.patch_reports[self.id] = deploy(ctx, ctx.ssh, mnt, self.sources)
