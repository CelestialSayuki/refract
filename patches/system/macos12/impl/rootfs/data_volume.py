"""macOS 加密 Data 用到的两件东西：ramdisk 上设 firmlink 的工具，开机挂上 Data 后加载 systembag 的包装。

firmlink：ramdisk 的 GNU tar 不带扩展属性，IPSW 系统卷目录上的 com.apple.fs.firmlink 铺卷时丢了；
APFS 不让 setxattr 直接写，tools/firmlinks 走 FSIOC_FIRMLINK_CTL（要求卷 role 已是 System）。

systembag：macOS 的 keybagd --init 是空壳，Data 的类密钥只能照 iOS 的路子由 systembag 提供。
launchd 的 mount-phase-2 调 `apfs_boot_util 2` 把 Data 挂到 /System/Volumes/Data；原程序改名，
原位放一个脚本：先跑原程序，参数是 2 且 Data 上有 keybags/systembag.kb 时，再用 create_systembag 的
macOS 版（macos12-21G115，按 macOS DSC 的 MobileKeyBag 偏移）--load 加载。加载器在系统卷 /usr/libexec，
不在 firmlink 目录里，并入 TrustCache。
"""
import json
import os
import shutil
import sys
import unicodedata
from pathlib import Path

from core import log
from core.context import REPO
from patches.system.macos12.impl.rootfs import deployed, ios_binary

BOOT_UTIL = "System/Library/Filesystems/apfs.fs/Contents/Resources/apfs_boot_util"
BOOT_UTIL_ORIG = BOOT_UTIL + ".refract-orig"
LOADER = "usr/libexec/refract-systembag"
# 不能写 Data：加载前类密钥还没有，在 Data 上建文件 AKS new_key 失败（e00002e2），重定向失败 sh 就不执行加载器
LOG = "/dev/console"
FIRMLINKS_SRC = Path(REPO) / "tools/firmlinks/refract-firmlinks.c"
FIRMLINKS = "usr/share/firmlinks"           # 系统卷上的 firmlink 清单（源路径\t Data 卷上的目标）

WRAPPER = f"""#!/bin/sh
# Refract：Data 挂上后加载 systembag（patches/system/macos12/impl/rootfs/data_volume.py）
/{BOOT_UTIL_ORIG} "$@"
rc=$?
if [ "$1" = 2 ] && [ -s /System/Volumes/Data/keybags/systembag.kb ]; then
    /{LOADER} --load /System/Volumes/Data >> {LOG} 2>&1
    echo "refract-systembag rc=$?" >> {LOG}
fi
exit $rc
"""


# 系统卷根下指到别处的符号链接（21G115）：层里写成 etc/… 实际落在 private/etc/…
ROOT_LINKS = {"etc": "private/etc", "tmp": "private/tmp", "var": "private/var", "home": "System/Volumes/Data/home"}
DATA_MOUNT = "system/volumes/data"          # Data 卷的挂载点（canonical 之后的写法）


def canonical(path):
    """比较用的路径：去掉多余的 / 和 .，根下的 etc、var、tmp、home 换成符号链接的目标，全部转小写
    （系统卷大小写不敏感）。"""
    def clean(text):
        return [part for part in unicodedata.normalize("NFD", text).casefold().split("/") if part not in ("", ".")]
    parts = clean(path)
    if ".." in parts:
        raise ValueError(f"路径里有 ..：{path}")
    if parts and parts[0] in ROOT_LINKS:
        parts = clean(ROOT_LINKS[parts[0]]) + parts[1:]
    return "/".join(parts)


def firmlink_sources(text):
    """usr/share/firmlinks 的内容 → firmlink 在系统卷上的落点（相对卷根，如 Library、usr/libexec/cups）。
    一条都没有（文件是空的、内容不对）时抛 ValueError：不能当成"没有落点"放行。"""
    sources = [line.split("\t", 1)[0].strip("/") for line in text.splitlines() if line.startswith("/") and "\t" in line]
    if not sources or not all(sources):
        raise ValueError(f"firmlink 清单是空的或格式不对（{len(text)} 字节）")
    return sources


def firmlinked(layer, sources):
    """覆盖层（本地目录）里落在 firmlink 落点上或其下的路径（相对层根）；按 canonical 比较。
    System/Volumes/Data 下面的一律算：开机后被挂上来的 Data 卷盖住，写进系统卷没有意义。"""
    if not sources:
        raise ValueError("firmlink 落点清单是空的")
    landings = {canonical(s) for s in sources}
    bad = []
    for here, dirs, files in os.walk(layer):
        rel = os.path.relpath(here, layer).replace(os.sep, "/")
        for name in dirs + files:
            path = name if rel == "." else f"{rel}/{name}"
            target = canonical(path)
            parts = target.split("/")
            if target.startswith(DATA_MOUNT + "/") or any("/".join(parts[:n + 1]) in landings for n in range(len(parts))):
                bad.append(path)
    return sorted(bad)


def read_firmlinks(ctx, who):
    """设备系统卷 usr/share/firmlinks 的内容。读不到、或者里面没有落点都停下（调用前系统卷要已挂在 /mnt6）。"""
    text = ctx.ssh.sh(f"cat /mnt6/{FIRMLINKS}").decode(errors="replace")       # 读取失败时 sh 直接退出
    try:
        firmlink_sources(text)
    except ValueError as exc:
        log.die(f"{who}：设备上的 /{FIRMLINKS} 不可用，系统卷没写完整？{exc}")
    return text


def firmlinks_set(ctx, sources):
    """系统卷上的 firmlink 设了没有。rootfs.macos_data 设完后才把 apfs_boot_util 改名，改名后的文件在就是设过；
    不在时再在落点目录里试建一个空目录：设了 firmlink 的目录在 ramdisk 里 mkdir 报 EPERM（设到一半中断过也认得出）。
    建不了一律按已设处理，宁可停下。"""
    probe = " ".join(f'"/mnt6/{s}"' for s in sources)
    out = ctx.ssh.sh(f'if [ -e "/mnt6/{BOOT_UTIL_ORIG}" ]; then echo set; exit 0; fi; '
                     f'for d in {probe}; do [ -d "$d" ] || continue; '
                     f'if mkdir "$d/.refract-probe" 2>/dev/null && /bin/rm -rf "$d/.refract-probe"; then :; '
                     f'else echo set; exit 0; fi; done; echo unset')
    return out.strip() != b"unset"


def check_layer(ctx, layer, who):
    """部署覆盖层之前（还没写任何东西）核对：设备系统卷 usr/share/firmlinks 列出的落点一个都不碰，碰了就停。
    装好的系统上 firmlink 已经设了，ramdisk 往这些目录写会 EPERM、写进去也被 Data 卷上的内容盖住；断点随代码变、
    会在装好的系统上自动重跑的覆盖层都先过这一关（ctx.installation.mount_system() 之后调用）。
    三种情况分开处理：清单读不到或是空的 → 停；读到了、层里有落点上的路径而 firmlink 还没设（全新安装，
    rootfs.macos_data 收尾时会把这些目录搬进 Data）→ 放行；已经设了 → 停。"""
    sources = firmlink_sources(read_firmlinks(ctx, who))
    bad = firmlinked(layer, sources)
    if not bad:
        return
    if firmlinks_set(ctx, sources):
        log.die(f"{who}：层里有 firmlink 落点上的路径，装好的系统上不能重跑：{', '.join(bad[:5])}")
    log.log(f"{who}：firmlink 还没设（全新安装），{len(bad)} 个落点上的路径随收尾搬进 Data")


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
    from patches.lib.systembag import build_helper
    import hashlib
    root = Path(ctx.wk("macos-data/layer"))
    report = root.parent / "layer.json"
    # 加载器源码 / 权限 / 构建参数变了要重编（之前只看 layer.json 在不在，改了 create_systembag.c 也沿用旧二进制）
    sources = [Path(REPO) / "tools/systembag/create_systembag.c",
               Path(REPO) / "tools/systembag/create_systembag.entitlements",
               Path(REPO) / "patches/lib/systembag.py", Path(__file__)]
    digest = hashlib.sha256(b"".join(p.read_bytes() for p in sources)).hexdigest()
    cached = json.loads(report.read_text()) if report.exists() else {}
    if cached:
        deployed.adopt(ctx, "rootfs.macos_data", lambda: [(h, 2) for h in cached["cdhashes"]])
    if root.exists() and cached.get("src") == digest:
        cdhashes = cached["cdhashes"]
    else:
        if root.exists():
            shutil.rmtree(root)
        loader = root / LOADER
        loader.parent.mkdir(parents=True)
        shutil.copyfile(build_helper(ctx, "macos12-21G115"), loader)
        loader.chmod(0o755)
        entitlements = (Path(REPO) / "tools/systembag/create_systembag.entitlements").read_bytes()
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
