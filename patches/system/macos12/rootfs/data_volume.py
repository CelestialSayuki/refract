"""macOS 的 Data 卷：建 systembag，把系统卷 firmlink 目录里的内容搬进 Data，设 firmlink，装开机加载 systembag 的包装。

macOS 12 开机时 launchd 的 mount-phase-2 调 `apfs_boot_util 2`，在根卷所在卷组里找 Data 挂到
/System/Volumes/Data，firmlink 随之生效：系统卷上 /private、/Library、/Users、/usr/local… 这些目录
（清单在 usr/share/firmlinks）只是落点，内容在 Data 卷对应位置。之前各补丁（firstboot 铺的模板、
SSH、LaunchDaemons…）都写在系统卷这些目录里，这里整体搬过去，系统卷上只留空目录，不必逐个改补丁。

顺序和 iOS 一样：加密 Data 先建 systembag（保留 BAG1，不重置 effaceable 区，见 patches/lib/keys/systembag），
再写文件。firmlink 的 fsctl 要求系统卷 role 已是 System，建卷时就设了（flow._slot_prepare_volumes）；
其余卷组字段由 rootfs.set_roles 最后写。

firmlink：ramdisk 的 GNU tar 不带扩展属性，IPSW 系统卷目录上的 com.apple.fs.firmlink 铺卷时丢了；
APFS 不让 setxattr 直接写，refract-firmlinks.c 走 FSIOC_FIRMLINK_CTL。

systembag 放在 Data 卷根下的 keybags/（iOS 的位置）。macOS 的 keybagd --init 是空壳，不找这里，Data 的类密钥
只能照 iOS 的路子由 systembag 提供：apfs_boot_util 改名，原位放一个脚本，先跑原程序，参数是 2 且 Data 上有
keybags/systembag.kb 时，再用 create_systembag 的 macOS 版（macos12-21G115，按 macOS DSC 的 MobileKeyBag 偏移）
--load 加载。加载器在系统卷 /usr/libexec，不在 firmlink 目录里，并入 TrustCache。
"""
import json
import os
import shutil
import stat
import sys
from pathlib import Path

from core import log
from core.context import REPO
from core.patch import Patch
from patches.system.macos12.rootfs import ios_binary

BOOT_UTIL = "System/Library/Filesystems/apfs.fs/Contents/Resources/apfs_boot_util"
BOOT_UTIL_ORIG = BOOT_UTIL + ".refract-orig"
LOADER = "usr/libexec/refract-systembag"
# 不能写 Data：加载前类密钥还没有，在 Data 上建文件 AKS new_key 失败（e00002e2），重定向失败 sh 就不执行加载器
LOG = "/dev/console"
FIRMLINKS = "/mnt6/usr/share/firmlinks"
TOOL = "/mnt6/.refract-firmlinks"
FIRMLINKS_SRC = Path(__file__).with_name("refract-firmlinks.c")

WRAPPER = f"""#!/bin/sh
# Refract：Data 挂上后加载 systembag（patches/system/macos12/rootfs/data_volume.py）
/{BOOT_UTIL_ORIG} "$@"
rc=$?
if [ "$1" = 2 ] && [ -s /System/Volumes/Data/keybags/systembag.kb ]; then
    /{LOADER} --load /System/Volumes/Data >> {LOG} 2>&1
    echo "refract-systembag rc=$?" >> {LOG}
fi
exit $rc
"""


def build_firmlinks(ctx):
    """ramdisk 上跑的 firmlink 工具（iOS 平台）。"""
    from core.iosbuild import build_macho
    from core.tools import run
    if sys.platform != "darwin":
        log.die("firmlink 工具需要在 macOS 上编译（iOS SDK 的 xattr 头）")
    output = Path(ctx.wk("macos-data/refract-firmlinks"))
    build_macho(FIRMLINKS_SRC, output, min_version="12.0", optimize="-O2")
    run(["codesign", "-s", "-", "-f", "--entitlements", str(FIRMLINKS_SRC.with_suffix(".entitlements")),
         str(output)])
    return output


def build(ctx):
    """返回 (覆盖到系统卷的目录, [cdhash])；加载器 4K 页重签。TrustCache 和安装各调一次，结果复用。"""
    from patches.lib.keys.systembag import build_helper
    import hashlib
    root = Path(ctx.wk("macos-data/layer"))
    report = root.parent / "layer.json"
    # 加载器源码 / 权限 / 构建参数变了要重编（之前只看 layer.json 在不在，改了 create_systembag.c 也沿用旧二进制）
    sources = [Path(REPO) / "patches/lib/keys/create_systembag.c",
               Path(REPO) / "patches/lib/keys/create_systembag.entitlements",
               Path(REPO) / "patches/lib/keys/systembag.py", Path(__file__)]
    digest = hashlib.sha256(b"".join(p.read_bytes() for p in sources)).hexdigest()
    cached = json.loads(report.read_text()) if report.exists() else {}
    if root.exists() and cached.get("src") == digest:
        cdhashes = cached["cdhashes"]
    else:
        if root.exists():
            shutil.rmtree(root)
        loader = root / LOADER
        loader.parent.mkdir(parents=True)
        shutil.copyfile(build_helper(ctx, "macos12-21G115"), loader)
        loader.chmod(0o755)
        entitlements = (Path(REPO) / "patches/lib/keys/create_systembag.entitlements").read_bytes()
        cdhashes = [ios_binary.sign(loader, entitlements, identifier="com.refract.systembag")]
        loader.with_name(loader.name + ".entitlements").unlink()
        report.write_text(json.dumps({"src": digest, "cdhashes": cdhashes}) + "\n")
    wrapper = root / BOOT_UTIL                    # 脚本不进 TrustCache，每次按当前内容重写
    wrapper.parent.mkdir(parents=True, exist_ok=True)
    wrapper.write_text(WRAPPER)
    wrapper.chmod(0o755)
    return root, cdhashes


def cdhashes(ctx):
    """信任缓存用：[(cdhash, 类型)]。"""
    return [(h, 2) for h in build(ctx)[1]]


class DataVolume(Patch):
    id = "rootfs.data_volume"
    layer = "rootfs"
    role = "finalize"
    feature = "macos"
    requires = ("rootfs.userland",)
    after = ("rootfs.finish",)
    own_bag_key = True                       # 只用自己的密钥标签：macOS 的 keybagd 不换这把密钥，不用改它
    note = "加密 Data：建 systembag，系统卷 firmlink 目录的内容搬进 Data"

    def apply(self, ctx, art=None):
        if ctx.t["volumes"].get("single_volume"):
            log.log("single_volume：跳过 Data（内容留在系统卷，不建 Data/不缝 firmlink）")
            return
        from patches.lib.keys.systembag import ensure_systembag
        installation = ctx.installation
        installation.mount_system()
        installation.mount_data()
        session = ctx.ssh
        ensure_systembag(ctx)
        moved = 0
        for line in session.sh(f"cat {FIRMLINKS}").decode(errors="replace").splitlines():
            if not line.startswith("/") or "\t" not in line:
                continue
            source, target = line.split("\t", 1)
            src, dst = f"/mnt6{source}", f"/mnt7/{target.strip()}"
            # 目标目录不存在时 APFS 缝 firmlink 查不到（vnode_lookupat ENOENT），空的源目录（如 /Volumes）也要建；
            # ramdisk 的 umask 是 0，属主和权限照 macOS 原版的源目录（/Users、/Applications 是 root:admin，/cores 1775）
            origin = os.path.join(ctx.mount_userland(), source.lstrip("/"))
            if not os.path.isdir(origin):           # 原版系统卷上没有落点（如 /AppleInternal），不设 firmlink
                continue
            st = os.stat(origin)
            session.sh(f'umask 022; mkdir -p "{dst}" && /usr/sbin/chown {st.st_uid}:{st.st_gid} "{dst}" '
                       f'&& /bin/chmod {stat.S_IMODE(st.st_mode):o} "{dst}"')
            # firmlink 设过之后，ramdisk 里 src 可能就是 dst：再搬就是把 Data 上的内容删掉
            where = session.sh(f'/usr/bin/stat -f %d:%i "{src}" "{dst}"', check=False).split()
            if len(set(where)) == 1 and len(where) == 2:
                log.log(f"{source} 已经在 Data 上")
                continue
            if session.sh(f'test -d "{src}" && [ -n "$(/bin/ls -A "{src}" 2>/dev/null)" ] && echo yes || true',
                          check=False).strip() != b"yes":
                continue
            # cp -Rp 保留属主与权限；ramdisk 写不了 SIP 属性会让 cp 返回非零（由开机时 rootless-init 补），不当失败
            session.sh(f'mkdir -p "{dst}" && /bin/cp -Rp "{src}/." "{dst}/" 2>/dev/null; true', timeout=3600)
            missing = session.sh(f'cd "{src}" && for p in * .[!.]* ..?*; do '
                                 f'{{ [ -e "$p" ] || [ -L "$p" ]; }} || continue; '
                                 f'[ -e "{dst}/$p" ] || [ -L "{dst}/$p" ] || echo "$p"; done', check=False).strip()
            if missing:
                log.die(f"{source} 有条目没搬进 Data：\n{missing.decode(errors='replace')}")
            session.sh(f'cd "{src}" && for p in * .[!.]* ..?*; do {{ [ -e "$p" ] || [ -L "$p" ]; }} || continue; '
                       f'/bin/rm -rf "$p"; done', check=False, timeout=3600)
            moved += 1
            log.log(f"{source} → Data/{target.strip()}")
        log.log(f"Data 卷：systembag 已建，{moved} 个 firmlink 目录的内容已搬入")

        session.deploy_path(str(build_firmlinks(ctx)), TOOL)
        out = session.sh(f'chmod 755 {TOOL} && {TOOL} /mnt6; rc=$?; /bin/rm -f {TOOL}; exit $rc',
                         check=False).decode(errors="replace")
        if "0 failed" not in out:
            log.die(f"设 firmlink 失败：\n{out}")
        log.log(out.strip().splitlines()[-1])

        layer, _ = build(ctx)
        orig, util = f"/mnt6/{BOOT_UTIL_ORIG}", f"/mnt6/{BOOT_UTIL}"
        session.sh(f'[ -e "{orig}" ] || /bin/mv "{util}" "{orig}"')
        session.deploy_path(str(layer), "/mnt6", uid=0, gid=0)
        session.sync()
        log.log("apfs_boot_util 已包装：挂上 Data 后加载 systembag")
