"""N66AP 的 Mav13 机型项。仅用于 D21 20H392 的 libTelephonyUtilDynamic。"""
import hashlib
from pathlib import PurePosixPath
import struct
from uuid import uuid4

from patches.device.s8000.ios16.impl.rootfs import cryptexes
from patches.lib.dyld_cache import CACHE, apply_edits, plan_edits

PATCH_ID = "rootfs.n66_telephony"
FILE = CACHE + ".05"
STOCK_SHA256 = "234242db42ca850987258eebad9b90f01ba812456cf55d7f643131fffce8ceca"
PATCHED_SHA256 = "5207d521c2a18bf12fd28e5e2b40f11fd252ef80846f5703e1cb784bc47ac81a"
STOCK_CDHASH = "8e8e33bdfd6648335ad57af018bf71751bc5e2ea"
PATCHED_CDHASH = "dc87ffb909586e26e3530bbc9138ca85923a227c"

# __TelephonyRadiosDetermineRadio 的末项和未命中分支。x11 为完整机型键，
# x8 在 0x1937c6214 开始指向全局变量页。保留调用方的 HardwareConfig。
SITE = 0x1937C714C
BEFORE = bytes.fromhex(
    "210100543f150071202400545f150071e02300545f01096ba02300548a230034"
    "69230034494027b03f310db9494027b03f350db9494027b03f390db91f810db9")
AFTER = struct.pack("<16I",
    # b.ne 7168；末项配置相等或任一为 5/0 时仍走原来的 75d8。
    0x540000E1, 0x7100153F, 0x7A451944, 0x7A491144,
    0x540023E0, 0x340023CA, 0x340023A9,
    # x12 = ('N' << 32) | 66；仅 N66（不含 N66m）使用 19H422 的 product 0x23。
    # 71a4 复用 J128 的 20H392 Mav13 路径，radio=2、vendor=1。
    0xD280084C, 0xF2C009CC, 0xEB0C017F, 0x52800469, 0x54000160,
    # 其他未识别机型仍将四个字段清零，然后走原来的返回分支。
    0xB90D311F, 0xB90D351F, 0xB90D391F, 0xB90D811F)


def plan(root):
    result = plan_edits(root, [(SITE, BEFORE, AFTER)], owner=PATCH_ID)
    file, = result["files"]
    directory, = file["directories"]
    if (file["path"] != FILE or directory["original_cdhash"] != STOCK_CDHASH
            or directory["cdhash"] != PATCHED_CDHASH or directory["page_size"] != 16384):
        raise ValueError("D21 SystemOS 子缓存或机型表版本不符")
    return result


def deploy(ctx, changes, *, profile=None, restore=False):
    """只修改已核对的副本。中断时原件保持完整，重跑重新核对整份文件。"""
    rd = ctx.ssh
    cryptexes.check_mount(ctx)
    root = cryptexes.STORE + "/OS"
    path = profile.FILE if profile else FILE
    stock = profile.STOCK_SHA256 if profile else STOCK_SHA256
    patched = profile.PATCHED_SHA256 if profile else PATCHED_SHA256
    before, after = (patched, stock) if restore else (stock, patched)
    dest = root + "/" + path
    parents = reversed(PurePosixPath(dest).parents[:-1])
    rd.sh(" && ".join(f"test -d {p} && test ! -L {p}" for p in parents))

    def digest(path):
        raw = rd.sh(f"test -f {path} && test ! -L {path} && cat {path}")
        return hashlib.sha256(raw).hexdigest()

    current = digest(dest)
    if current == after:
        return False
    if current != before:
        raise ValueError(f"目标 {path} 已有其他改动，保留原件")
    suffix = ".n66-" + uuid4().hex
    tmp = dest + suffix
    file, = changes["files"]
    file = dict(file, path=path + suffix)
    if restore:
        for key in ("code_edits", "hash_edits"):
            file[key] = [dict(e, before=e["after"], after=e["before"]) for e in file[key]]
    staged = dict(changes, files=[file])
    try:
        rd.sh(f"test ! -e {tmp} && test ! -L {tmp} && cp -p {dest} {tmp}")
        apply_edits(rd, root, staged)
        if digest(tmp) != after:
            raise ValueError("N66 机型表临时文件回读不符，保留原件")
        rd.sh(f"mv -f {tmp} {dest} && sync")
    finally:
        rd.sh(f"rm -f {tmp}", check=False)
    return True
