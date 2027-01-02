"""iOS 16 palera1n rootful bootstrap 部署（与 rootless_bootstrap.py 二选一，照 15 rootful_bootstrap）。

- 内核：KPF 带根卷 RW 重挂载补丁；设备树的 System 条目改 rw（dt.rootful_data）。
- 用户态：procursus CF1900 rootful bootstrap 解到 System16 根；其中 private/var/* 落到 Data16。
- SSH：CF1900 不带 openssh，与 15 一样用 checkra1n overlay 的 dropbearmulti（端口 22，密钥 + root/alpine）；
  开关 ssh_usb_only 打开时照 15 rootful 只听 127.0.0.1:44、`-s` 只认密钥，root 口令随机且不保存。dropbear 不支持 ed25519，客户端私钥是
  state/<设备>/ios16-ssh/id_rsa（公钥写到设备 /var/root/.ssh/authorized_keys）；
  仅 USB 时登录：iproxy 2244 44，再 ssh -i <私钥> -p 2244 root@127.0.0.1。
- 首次开机由 launchd 任务 com.refract.ios16.rootful-bootstrap（launchd_edit）跑 /usr/libexec/refract/bootstrap-init.sh：
  prep_bootstrap、root 口令、dropbear、离线装 Sileo（只一次）。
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
from patches.jailbreak.palera1n.rootfs.rootful_paths import relative, storage
from patches.jailbreak.palera1n.upstream import artifacts, sileo
from patches.lib.keys import keep_data
from patches.jailbreak.palera1n.rootfs.boot_job import add as add_job
from patches.system.ios16.rootfs.common import REPO, data, source, system

DROPBEAR = REPO / "donors/checkra1n/overlay-files/usr/bin/dropbearmulti"
ENTITLEMENTS = REPO / "patches/jailbreak/palera1n/runtime/runtime.entitlements"
KEYDIR = Path(target.state_dir()) / "ios16-ssh"

LIBEXEC = "/usr/libexec/refract"
INIT = LIBEXEC + "/bootstrap-init.sh"
DEBS = "/.refract/offline-debs"
SSH_LABEL = "com.refract.ios16.dropbear"
HOST_KEY = "/var/lib/refract/dropbear_rsa_host_key"


def _sileo(spec, out):
    """rootful Sileo：15 同一套 ad-hoc 重签（app 前缀 Applications/Sileo.app）。"""
    deb, _ = sileo.prepare(out, spec["sileo.deb"], artifacts._zstd(), app_prefix="Applications/Sileo.app")
    return Path(deb)


def _dropbear(directory):
    out = directory / "dropbearmulti"
    out.write_bytes(DROPBEAR.read_bytes())
    subprocess.run(["codesign", "-s", "-", "-f", "--timestamp=none", "--pagesize", "4096",
                    "--identifier", "com.refract.ios16.dropbear", "--generate-entitlement-der", "--entitlements", str(ENTITLEMENTS), str(out)],
                   check=True, capture_output=True)
    out.chmod(0o755)
    return out


def _split_bootstrap(bootstrap):
    """归档成员按运行时落点拆成 System16 / Data16 两个 tar（private/var/* → Data 根）。

    成员名先按 paths.relative 规整；硬链接目标按同样规则改写，且必须落在同一个卷里、指向
    已出现过的成员；任何成员都不能穿过前面出现的符号链接父目录（否则 tar 会顺着链接写到挂载点外）。"""
    tars = {k: io.BytesIO() for k in ("system", "data")}
    writers = {k: tarfile.open(fileobj=v, mode="w", format=tarfile.PAX_FORMAT) for k, v in tars.items()}
    seen = {"system": {}, "data": {}}                 # 卷内路径 → 成员类型
    raw = subprocess.run(["zstd", "-dc", str(artifacts.DOWNLOADS / bootstrap)],
                         check=True, capture_output=True).stdout
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as src:
        for m in src:
            if not (m.isfile() or m.isdir() or m.issym() or m.islnk()):
                raise ValueError(f"bootstrap tar 含不支持的成员类型：{m.name!r}")
            name = relative(m.name)
            if name is None:
                continue
            kind, name = storage(name)
            if name is None:
                continue
            parts = name.split("/")
            for i in range(1, len(parts)):
                if seen[kind].get("/".join(parts[:i])) == "sym":
                    raise ValueError(f"bootstrap tar 成员穿过符号链接父目录：{m.name!r}")
            if m.islnk():
                link_kind, link = storage(relative(m.linkname))
                if link_kind != kind or not link or seen[kind].get(link) not in ("file",):
                    raise ValueError(f"bootstrap tar 硬链接目标无效或跨卷：{m.name!r} -> {m.linkname!r}")
                m.linkname = link
            m.name = name
            seen[kind][name] = "sym" if m.issym() else "dir" if m.isdir() else "file"
            writers[kind].addfile(m, src.extractfile(m) if m.isfile() else None)
    for w in writers.values():
        w.close()
    return tars["system"].getvalue(), tars["data"].getvalue()


def _dropbear_job(usb_only):
    return {
        "Label": SSH_LABEL,
        # usb_only：-s 禁止密码登录，只听回环 44（经 usbmux/iproxy 访问），不暴露在 Wi-Fi 上
        "ProgramArguments": [LIBEXEC + "/dropbearmulti", "dropbear", "-F", "-E",
                             *(["-s", "-p", "127.0.0.1:44"] if usb_only else ["-p", "22"]), "-r", HOST_KEY],
        "UserName": "root", "RunAtLoad": True, "KeepAlive": True, "ThrottleInterval": 10,
        "EnvironmentVariables": {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "HOME": "/var/root"},
    }


def _init_sh(pubkey_text, usb_only):
    return ("""\
#!/bin/sh
# refract iOS 16 rootful 开机初始化——由 com.refract.ios16.rootful-bootstrap LaunchDaemon 调用
set -u
PATH=/usr/bin:/bin:/usr/sbin:/sbin
export PATH HOME=/var/root TMPDIR=/var/tmp NO_PASSWORD_PROMPT=1

echo 'refract ios16 rootful: bootstrap-init start'

# 上游 prep_bootstrap.sh 只跑一次（跑完删掉自己）；这份没有 openssh 那行
if [ -f /prep_bootstrap.sh ]; then
    echo 'refract ios16 rootful: prep_bootstrap'
    /bin/sh /prep_bootstrap.sh || echo 'refract ios16 rootful: prep_bootstrap failed (continuing)'
    rm -f /prep_bootstrap.sh
fi

mkdir -p /var/root/.ssh
printf '%s\\n' '""" + pubkey_text.strip() + """' > /var/root/.ssh/authorized_keys
chown 0:0 /var/root/.ssh /var/root/.ssh/authorized_keys
chmod 700 /var/root/.ssh
chmod 600 /var/root/.ssh/authorized_keys

# root 口令：开关 ssh_usb_only 打开时是 13 位随机 crypt 字符（不对应任何可知密码），否则 alpine（经典 DES 哈希）
if [ @SSH_USB_ONLY@ = 1 ]; then
    if [ ! -f /var/lib/refract/ssh-account-hardened ] || grep -q '^root:/smx7MYTQIi2M:' /etc/master.passwd; then
        pwhash=$(LC_ALL=C tr -dc 'A-Za-z0-9./' < /dev/urandom | head -c 13)
        [ "${#pwhash}" -eq 13 ] || pwhash='*'
        sed -i "s|^root:[^:]*:|root:$pwhash:|" /etc/master.passwd
        unset pwhash
        pwd_mkdb -p /etc/master.passwd
        mkdir -p /var/lib/refract && : > /var/lib/refract/ssh-account-hardened
    fi
else
    rm -f /var/lib/refract/ssh-account-hardened
    if ! grep -q '^root:/smx7MYTQIi2M:' /etc/master.passwd; then
        sed -i 's|^root:[^:]*:|root:/smx7MYTQIi2M:|' /etc/master.passwd
        pwd_mkdb -p /etc/master.passwd
    fi
fi

# dropbear；主机密钥首次生成
if [ ! -s """ + HOST_KEY + """ ]; then
    mkdir -p /var/lib/refract
    """ + LIBEXEC + """/dropbearmulti dropbearkey -t rsa -f """ + HOST_KEY + """
    chmod 600 """ + HOST_KEY + """
fi
if ! launchctl print system/""" + SSH_LABEL + """ >/dev/null 2>&1; then
    echo 'refract ios16 rootful: loading dropbear'
    launchctl bootstrap system """ + LIBEXEC + """/dropbear.plist
fi

# Sileo 与依赖：未装时离线安装一次
if ! dpkg-query -W -f='${Status}' org.coolstar.sileo 2>/dev/null | grep -q 'install ok installed'; then
    echo 'refract ios16 rootful: installing offline debs'
    dpkg -i """ + DEBS + """/*.deb || echo 'refract ios16 rootful: dpkg -i failed (continuing)'
    dpkg --configure -a || echo 'refract ios16 rootful: dpkg --configure failed (continuing)'
fi
# 系统里没登记 Sileo 才登记（升级迁移、重建登记库都会丢）；已登记时重跑会让正在启动的 Sileo 崩
if [ -d /Applications/Sileo.app ] && ! uicache -l 2>/dev/null | grep -q org.coolstar.SileoStore; then
    count=0
    while [ "$count" -lt 5 ]; do
        uicache -p /Applications/Sileo.app && break
        count=$((count + 1))
        sleep 3
    done
fi

# 越狱开机：跑 rc.d、加载越狱 LaunchDaemons（palera1n 由 launchd hook 在开机早期做，这里由开机脚本补做）；
# refract.py boot --safe-mode（boot-args 带 refract_safe=1）时都跳过，sshd 照常（palera1n 安全模式也保留 sshd）
case " $(sysctl -n kern.bootargs 2>/dev/null) " in
*" refract_safe=1 "*)
    echo 'refract ios16 rootful: safe mode, skipping rc.d and LaunchDaemons' ;;
*)
    for script in /etc/rc.d/*; do
        if [ -x "$script" ]; then "$script" || echo "refract ios16 rootful: $script failed"; fi
    done
    launchctl bootstrap system /Library/LaunchDaemons || true ;;
esac

echo 'refract ios16 rootful: bootstrap-init done'
""").replace("@SSH_USB_ONLY@", "1" if usb_only else "0")


def deploy(ctx, rd, system, data, patch):
    """system / data：System16、Data16 挂载点（Data16 已初始化，未装过 rootless）。patch：用哪份上游清单。"""
    usb_only = ssh_access.usb_only(ctx)
    out = source(ctx).out / "rootful"
    out.mkdir(parents=True, exist_ok=True)
    spec = artifacts.fetch(patch.sources)
    debs = [artifacts.DOWNLOADS / n for n in patch.offline_debs] + [_sileo(spec, out)]
    dropbear = _dropbear(out)
    private_key, public_key = ssh_access.client_key(KEYDIR, "rsa", "refract-ios16-rootful")
    rd.sh(f"test -f {data}/.refract-{ctx.t['version']}-data")
    if rd.sh(f"test -e {data}/jb && echo yes || true").strip() == b"yes":
        raise RuntimeError("Data16 已装 rootless（/var/jb），rootful 只能装在干净的 System16/Data16 上")
    if rd.sh(f"test -f {system}/.procursus_strapped && echo yes || true").strip() != b"yes":
        system_tar, data_tar = _split_bootstrap(patch.bootstrap)
        with tarfile.open(fileobj=io.BytesIO(data_tar)) as archive:
            names = archive.getnames()
        # umask 022：-p 照归档保留成员自身的权限，tar 自行补建的中间目录（归档里没有的）不会继承
        # ramdisk shell 的宽松 umask
        rd.sh(f"umask 022; tar --numeric-owner -xpf - -C {system}", data=system_tar, timeout=1800)
        with keep_data.open_parents(ctx, names):             # 保留数据且有锁屏密码时，现有目录里新建不了文件
            rd.sh(f"umask 022; tar --numeric-owner -xpf - -C {data}", data=data_tar, timeout=1800)
    # 存放 root 运行的 init、dropbear 与离线 deb 的目录：root 所有、755。之前部署留下的 0777
    # 不会被 mkdir -p 改掉，所以这里每次都显式 chown/chmod
    with keep_data.open_parents(ctx, ["root/.ssh"]):
        rd.sh(f"umask 022; mkdir -p {system}{LIBEXEC} {system}{DEBS} {data}/root/.ssh && "
              f"/usr/sbin/chown 0:0 {system}{LIBEXEC} {system}/.refract {system}{DEBS} && "
              f"chmod 755 {system}{LIBEXEC} {system}/.refract {system}{DEBS} && chmod 700 {data}/root/.ssh")
    rd.deploy_path(str(dropbear), f"{system}{LIBEXEC}/dropbearmulti")
    with tempfile.TemporaryDirectory() as tmp:
        init, job = Path(tmp) / "init.sh", Path(tmp) / "dropbear.plist"
        init.write_text(_init_sh(public_key.read_text(), usb_only))
        job.write_bytes(plistlib.dumps(_dropbear_job(usb_only), fmt=plistlib.FMT_XML))
        rd.deploy_path(str(init), f"{system}{INIT}")
        rd.deploy_path(str(job), f"{system}{LIBEXEC}/dropbear.plist")
    for deb in debs:
        rd.deploy_path(str(deb), f"{system}{DEBS}/{deb.name}")
    rd.sh(f"/usr/sbin/chown -R 0:0 {system}{LIBEXEC} {system}/.refract && "
          f"chmod 755 {system}{LIBEXEC}/dropbearmulti {system}{INIT} && "
          f"chmod 644 {system}{LIBEXEC}/dropbear.plist {system}{DEBS}/*.deb && sync")
    return dict(private_key=str(private_key))


def boot_job(cache, version):
    add_job(cache, f"com.refract.{version}.rootful-bootstrap", ["/bin/sh", INIT], "/usr/bin:/bin:/usr/sbin:/sbin", "/var/root")


class RootfulBootstrap(Patch):
    id = "rootfs.rootful_bootstrap"
    layer = "rootfs"
    role = "finalize"
    feature = "rootful"
    settings = ssh_access.SETTINGS
    requires = ("rootfs.finish", "rootfs.launchd_cache", "dt.rootful_data")
    after = ("rootfs.finish", "rootfs.baseband_firmware")
    note = "CF1900 rootful bootstrap + dropbear"
    sources = artifacts.ROOTFUL_PROFILE.with_name("rootful-sources-1900.json")
    bootstrap = "bootstrap-1900.tar.zst"
    offline_debs = ("dhinakg-keyring_2023.04.02_all-rootful-1900.deb", "libkrw0-tfp0_1.1.1_iphoneos-arm-1900.deb")

    def fetch(self, ctx):
        artifacts.fetch()
        artifacts.fetch(self.sources)

    def launchd_edit(self, ctx, cache):
        boot_job(cache, ctx.t["version"])

    def apply(self, ctx, art=None):
        ctx.patch_reports[self.id] = deploy(ctx, ctx.ssh, system(ctx), data(ctx), self)
