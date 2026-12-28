"""给原机 iOS 12 装 USB SSH（诊断用，做法同 13：checkra1n 补丁 + /binpack + launchd 启动项）。

    python3 -m core.boot12_ssh build      离线生成 build/ios12-ssh：启动包和要放进 s1 的文件
    python3 -m core.boot12_ssh install    设备在 ramdisk：装进 s1（原 xpcd_cache.dylib 留作 .refract-orig）
    python3 -m core.boot12_ssh remove     设备在 ramdisk：还原

启动用上机面板选“原机 iOS 12 + SSH”。原来的 build/ios12 不动，用它启动就是没改过内核的 12。
连接：iproxy 2244 44，root/alpine 或 state/<设备>/checkra1n-ssh 的密钥。
"""
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from patches.jailbreak.checkra1n.rootfs import checkra1n_bootstrap as checkra1n
from patches.lib.userland import macho_patch
from patches.lib.userland.dsc_derive.macho import is_macho

from . import boot12, log, target
from .context import Context, REPO
from .ramdisk import Ramdisk
from .tools import Tools, run
from .trustcache import TrustCache

WORK = Path(REPO) / "build/ios12-ssh"
BOOTARGS = "rd=disk0s1s1 serial=3 camLogging=255"             # camLogging：相机驱动自己的日志开关，12 和 13 都认
CACHE = "System/Library/Caches/com.apple.xpcd/xpcd_cache.dylib"
SECTION = (0xe6c, 0xcf149)                                      # 12.5.8 xpcd_cache.dylib 的 __TEXT,__xpcd_cache（二进制 plist）
LABEL = "com.refract.ssh"
INIT = """\
#!/binpack/bin/bash
export PATH=/binpack/usr/bin:/binpack/bin:/binpack/usr/sbin:/binpack/sbin:/usr/bin:/bin:/usr/sbin:/sbin
export HOME=/var/root
umask 077
key=/private/var/dropbear_rsa_host_key
if [ ! -s $key ]; then
    /binpack/usr/bin/dropbearkey -t rsa -f $key || exit 1
fi
mkdir -p /private/var/root/.ssh
cat /binpack/etc/refract-authorized_keys > /private/var/root/.ssh/authorized_keys
exec /binpack/usr/sbin/dropbear -F -E -p 127.0.0.1:44 -S /binpack/bin/bash -r $key
"""


def _context():
    return Context(target.native(), workdir=str(WORK))


def _kernel(tools, im4p):
    w = lambda name: str(WORK / name)
    tools.img4_extract(im4p, w("kc.stock.raw"))
    env = dict(os.environ, N56_KPF_OUTPUT=w("kc.kpf.raw"))
    result = subprocess.run([str(Path(REPO) / "tools/checkra1n-kpf/checkra1n/kpf-test/kpf-test.macos"), "-n", w("kc.stock.raw")],
                            env=env, capture_output=True, text=True)
    if result.returncode or "Applied patchset" not in result.stdout + result.stderr:
        log.die("12.5.8 内核打补丁失败：\n" + (result.stdout + result.stderr)[-2000:])
    lib = Path(REPO) / "patches/lib/kernel"
    img4lib = Path(REPO) / "tools/img4lib"
    run(["cc", "-O2", "-I", str(img4lib), str(lib / "mkcomplzss.c"), str(img4lib / "lzss.c"), "-o", w("mkcomplzss")])
    run([w("mkcomplzss"), w("kc.kpf.raw"), w("kc.lzss")])
    run([sys.executable, str(lib / "append_watchtower.py"), im4p, w("kc.lzss"), w("kc.full.lzss")])
    tools.img4_sign_replace(im4p, w("boot_KC.img4"), "rkrn", w("kc.full.lzss"))
    tools.img4_extract(w("boot_KC.img4"), w("kc.roundtrip.raw"))
    if Path(w("kc.roundtrip.raw")).read_bytes() != Path(w("kc.kpf.raw")).read_bytes():
        log.die("KC 打包后解出与输入不一致")


def _launchd_cache(ctx, dest):
    """12 的 launchd 只起清单里登记的服务。清单是 dylib 里的一段 plist，加一条后写回原处再重签。"""
    with tempfile.TemporaryDirectory() as mount:
        subprocess.run(["hdiutil", "attach", "-readonly", "-nobrowse", "-mountpoint", mount, boot12.system_image(ctx)],
                       check=True, capture_output=True)
        try:
            version = plistlib.loads((Path(mount) / "System/Library/CoreServices/SystemVersion.plist").read_bytes())
            if version["ProductBuildVersion"] != "16H88":
                log.die(f"系统镜像不是 12.5.8：{version['ProductBuildVersion']}")
            data = bytearray((Path(mount) / CACHE).read_bytes())
        finally:
            subprocess.run(["hdiutil", "detach", mount], check=True, capture_output=True)
    at, size = SECTION
    cache = plistlib.loads(bytes(data[at:at + size]))
    cache["LaunchDaemons"][f"/System/Library/LaunchDaemons/{LABEL}.plist"] = {
        "Label": LABEL, "UserName": "root", "RunAtLoad": True, "KeepAlive": True, "ThrottleInterval": 10,
        "POSIXSpawnType": "Interactive",
        "ProgramArguments": ["/binpack/bin/bash", "--noprofile", "--norc", "/binpack/refract-init.sh"],
        "StandardErrorPath": "/var/log/refract-ssh.log", "StandardOutPath": "/var/log/refract-ssh.log"}
    raw = plistlib.dumps(cache, fmt=plistlib.FMT_BINARY)
    if len(raw) > size:
        log.die("服务清单放不下")
    # 苹果的解析器要求偏移表紧贴尾部，所以零补在偏移表前面，再改尾部最后 8 字节记的表位置
    pad, table = size - len(raw), int.from_bytes(raw[-8:], "big")
    data[at:at + size] = raw[:table] + bytes(pad) + raw[table:-8] + (table + pad).to_bytes(8, "big")
    blob = bytes(data[at:at + size])
    # plutil 和 launchd 一样严格，Python 的 plistlib 不检查这一点
    if plistlib.loads(blob) != cache or subprocess.run(["plutil", "-lint", "-"], input=blob, capture_output=True).returncode:
        log.die("服务清单写回后读不出来")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    macho_patch.sign(dest, *macho_patch.SHA1_SHA256, *macho_patch.PAGE_4K, identifier="com.apple.xpcd_cache", verify=True)


def build():
    ctx, original = _context(), boot12.BOOTARGS
    WORK.mkdir(parents=True, exist_ok=True)
    boot12.BOOTARGS = BOOTARGS
    try:
        boot12.build(ctx)
    finally:
        boot12.BOOTARGS = original
    tools = Tools(ctx)
    log.log("内核：checkra1n 补丁")
    _kernel(tools, str(WORK / "kernelcache.release.ipad4"))
    root = WORK / "rootfs"
    shutil.rmtree(root, ignore_errors=True)
    assets = Path(ctx.src("checkra1n"))
    shutil.copytree(assets / "overlay-files", root / "binpack", symlinks=True)
    (root / "binpack/refract-init.sh").write_text(INIT)
    (root / "binpack/refract-init.sh").chmod(0o755)
    checkra1n.install_ssh_key(root, assets)
    _launchd_cache(ctx, root / CACHE)
    hashes = dict(TrustCache._cdhash_any(str(p)) for p in sorted(root.rglob("*")) if p.is_file() and not p.is_symlink() and is_macho(p))
    im4p = next(WORK.glob("*.trustcache"))
    tools.img4_extract(str(im4p), str(WORK / "tc.stock.raw"))
    (WORK / "tc.raw").write_bytes(TrustCache.merge((WORK / "tc.stock.raw").read_bytes(), hashes))
    tools.img4_sign_replace(str(im4p), str(WORK / "boot_TC.img4"), "rtsc", str(WORK / "tc.raw"))
    tools.img4_extract(str(WORK / "boot_TC.img4"), str(WORK / "tc.roundtrip.raw"))
    if (WORK / "tc.roundtrip.raw").read_bytes() != (WORK / "tc.raw").read_bytes():
        log.die("信任缓存打包后解出与输入不一致")
    log.log(f"完成：{WORK}，信任缓存加了 {len(hashes)} 条")


def install():
    root, rd = WORK / "rootfs", Ramdisk(_context())
    rd.start_proxy()
    if not rd._alive():                                             # 只认已经在跑的 ramdisk，不自己引导
        log.die("ramdisk 没连上")
    rd.umount("/mnt1")                                               # 起会话时可能已经只读挂上了
    rd.mount(1, "/mnt1")
    if plistlib.loads(rd.sh("cat /mnt1/System/Library/CoreServices/SystemVersion.plist"))["ProductBuildVersion"] != "16H88":
        log.die("s1 不是 12.5.8")
    orig = f"/mnt1/{CACHE}.refract-orig"
    rd.sh(f'[ -e "{orig}" ] || cp -p "/mnt1/{CACHE}" "{orig}"')
    rd.deploy_path(str(root / "binpack"), "/mnt1/binpack", uid=0, gid=0)
    rd.deploy_path(str(root / CACHE), f"/mnt1/{CACHE}", uid=0, gid=0)
    rd.sh(f'/usr/sbin/chown 0:0 "/mnt1/{CACHE}" && chmod 755 "/mnt1/{CACHE}"')
    if rd.sh(f'cat "/mnt1/{CACHE}"') != (root / CACHE).read_bytes():
        log.die("服务清单写进去后读回不一致")
    rd.sync()
    rd.umount("/mnt1")


def remove():
    rd = Ramdisk(_context())
    rd.start_proxy()
    if not rd._alive():                                             # 只认已经在跑的 ramdisk，不自己引导
        log.die("ramdisk 没连上")
    rd.umount("/mnt1")
    rd.mount(1, "/mnt1")
    rd.sh(f'[ -e "/mnt1/{CACHE}.refract-orig" ] && mv "/mnt1/{CACHE}.refract-orig" "/mnt1/{CACHE}" && rm -rf /mnt1/binpack')
    rd.sync()
    rd.umount("/mnt1")


if __name__ == "__main__":
    os.environ.setdefault(target.DEVICE_ENV, "j72")
    {"build": build, "install": install, "remove": remove}[sys.argv[1]]()
