"""APFS（15.8.8）挂载时识别"根卷组的 Data"，照 macOS 12.6 apfs handle_mount 补上。

macOS 12 的 apfs handle_mount 在 nx_volume_group_update 之后（mac 0xfffffe000a4115f8–0x41174c）：
本卷是 Data、和根卷（System、apfs、有 VOLGRP_SYSTEM_INO_SPACE）同卷组时，给两个 fs 的状态位置卷组互联
（fs+0x120 bit26），再置 MNTK_SYSTEM（无 nofirmlinks，或挂在 /System/Volumes/Data）和 MNTK_SYSTEMDATA；
VM 卷挂在 /System/Volumes/VM 置 swap；VM/xART 卷加 noexec|nobrowse|noatime。
iOS 版在 nx_volume_group_update 之后直接返回，互联位没人置，可它自己有两处读这一位（见 FINGERPRINTS）。

逻辑见 apfs_volume_group_data.c，跳板见 apfs_volume_group_data.S。地址是 iPadOS 15.8.8 19H422 J81
内核未滑动的 VA，构建时逐字核对原指令。
"""
import struct
from pathlib import Path

from patches.lib import kcc
from patches.lib.cave import allocate_prelink
from patches.lib.kernel import Kernel

IMPL = Path(__file__).parent
NOP = 0xd503201f

CALL_UPDATE = 0xfffffff006766294          # bl nx_volume_group_update(nx, fs, 0, 0)
SITE = 0xfffffff00676629c                 # cbz w0, RETURN
RETURN = 0xfffffff0067662c8               # handle_mount 返回段 ldur x8, [x29, #-0x58]
NX_VOLUME_GROUP_UPDATE = 0xfffffff00675d4e8

# C 里用到的 J81 结构偏移，各取一处原生代码核对（原指令字）
FINGERPRINTS = {
    CALL_UPDATE: 0x97ffdc95,              # bl nx_volume_group_update
    SITE: 0x34000160,                     # cbz w0, RETURN
    RETURN: 0xf85a83a8,                   # ldur x8, [x29, #-0x58]
    0xfffffff006765c4c: 0xf9012295,       # str x21, [x20, #0x240]         FS_MP
    0xfffffff006765d38: 0xf9409e88,       # ldr x8, [x20, #0x138]          FS_PARENT（Data 卷组判断前）
    0xfffffff00676600c: 0x52833c08,       # mov w8, #0x19e0                FS_LOCK
    0xfffffff00676601c: 0xf9409288,       # ldr x8, [x20, #0x120]          FS_FLAGS（持 FS_LOCK 改）
    0xfffffff006766024: 0xb27a0108,       # orr x8, x8, #0x40
    0xfffffff0067a44c8: 0x52838388,       # mov w8, #0x1c1c                FS_NOFIRMLINKS（"mount no firmlinks"）
    0xfffffff00672fb5c: 0x39448c08,       # ldrb w8, [x0, #0x123]          互联位读者 1
    0xfffffff00672fb60: 0x361008e8,       # tbz w8, #2, ...
    0xfffffff0067674f4: 0x39448ea8,       # ldrb w8, [x21, #0x123]         互联位读者 2（System/Data inode 号互译）
    0xfffffff0067674f8: 0x36100448,       # tbz w8, #2, ...
}
KPI = ("vfs_flags", "vfs_setflags", "vfs_statfs", "vfs_fsprivate", "vfs_rootvnode", "vnode_mount",
       "vnode_put", "uuid_is_null", "uuid_compare", "lck_mtx_lock", "lck_mtx_unlock", "strcmp",
       "vfs_setmntsystem", "vfs_setmntsystemdata", "vfs_setmntswap")
# vfs_setmnt* 的置位指令（函数入口 +0x20/+0x24）：确认符号指向的是 MNTK_SYSTEM/SYSTEMDATA/SWAP
SETMNT = {"vfs_setmntsystem": (0x20, 0x321a0108),        # orr w8, w8, #0x40
          "vfs_setmntsystemdata": (0x20, 0x32050108),    # orr w8, w8, #0x8000000
          "vfs_setmntswap": (0x24, 0x2a090108)}          # orr w8, w8, w9（w9 = 0x140）


def _branch(pc, target, word, bits, what):
    delta = target - pc
    span = 1 << (bits + 1)
    if delta % 4 or not -span <= delta < span:
        raise ValueError(f"{what} 跳不到: {pc:#x}->{target:#x}")
    return word | ((delta >> 2) & ((1 << bits) - 1)) << (5 if bits == 19 else 0)


def build(ctx, art):
    kernel = Kernel(art)
    for va, word in FINGERPRINTS.items():
        if struct.unpack_from("<I", kernel.data, kernel.offset(va, 4))[0] != word:
            raise ValueError(f"APFS handle_mount @ {va:#x} 原指令不符")
    imm = FINGERPRINTS[CALL_UPDATE] & 0x3ffffff
    if CALL_UPDATE + ((imm - (1 << 26) if imm & (1 << 25) else imm) << 2) != NX_VOLUME_GROUP_UPDATE:
        raise ValueError("挂钩点前不是 nx_volume_group_update")

    symbols = {k.lstrip("_"): v for k, v in kernel.symbols().items()}
    missing = [n for n in KPI if n not in symbols]
    if missing:
        raise ValueError(f"内核缺符号: {', '.join(missing)}")
    for name, (at, word) in SETMNT.items():
        if struct.unpack_from("<I", kernel.data, kernel.offset(symbols[name] + at, 4))[0] != word:
            raise ValueError(f"{name} 函数体不符")

    work = Path(ctx.wk("apfs_volume_group_data"))
    objs = kcc.compile_sources([IMPL / "apfs_volume_group_data.c", IMPL / "apfs_volume_group_data.S"], work)
    code, data_size, _ = kcc.link(objs, 0xfffffff000000000, 0, symbols)
    if data_size:
        raise ValueError("卷组 Data 识别代码不应有可写状态")
    base = allocate_prelink(kernel, len(code), near=SITE)
    code, _, labels = kcc.link(objs, base, 0, symbols)
    code = bytearray(code)
    labels = {k.lstrip("_"): v for k, v in labels.items()}

    back = labels["hk_vg_data_back"] - base
    if struct.unpack_from("<I", code, back)[0] != NOP:
        raise ValueError("占位 hk_vg_data_back 不是 NOP")
    struct.pack_into("<I", code, back, _branch(labels["hk_vg_data_back"], RETURN, 0x14000000, 26, "回跳"))

    data = bytearray(kernel.data)
    # cbz w0, imm19：只换目标，保留寄存器与条件
    hook = _branch(SITE, labels["hk_vg_data"], 0x34000000, 19, "挂钩")
    struct.pack_into("<I", data, kernel.offset(SITE, 4), hook)
    off = kernel.offset(base, len(code))
    data[off:off + len(code)] = code
    out = ctx.wk("kc.apfs-volume-group-data.raw")
    with open(out, "wb") as f:
        f.write(data)
    return out
