"""APFS 挂载时识别"根卷组的 Data"，照 macOS 12.6 apfs handle_mount 补上。

逻辑见 apfs_volume_group_data.c，跳板见 apfs_volume_group_data.S。
各机型的未滑动 VA 与指纹表由 ports 的 kc_sites 提供，构建时逐字核对原指令。
"""
import struct
from pathlib import Path

from patches.lib.epitaxy import isa
from patches.lib.kernel import kcc
from patches.lib.kernel.cave import allocate_prelink
from patches.lib.kernel.step import KernelStep
from patches.system.macos12.kc import _sites

HERE = Path(__file__).parent
NOP = 0xd503201f
KPI = ("vfs_flags", "vfs_setflags", "vfs_statfs", "vfs_fsprivate", "vfs_rootvnode", "vnode_mount",
       "vnode_put", "uuid_is_null", "uuid_compare", "lck_mtx_lock", "lck_mtx_unlock", "strcmp",
       "vfs_setmntsystem", "vfs_setmntsystemdata", "vfs_setmntswap")
SETMNT = {"vfs_setmntsystem": (0x20, 0x321a0108),        # orr w8, w8, #0x40
          "vfs_setmntsystemdata": (0x20, 0x32050108),    # orr w8, w8, #0x8000000
          "vfs_setmntswap": (0x24, 0x2a090108)}          # orr w8, w8, w9（w9 = 0x140）


def install(ctx, ed):
    cfg = _sites.load(ctx, "APFS_VOLUME_GROUP_DATA")
    call_update = cfg["call_update"]
    site = cfg["site"]
    return_va = cfg["return_va"]
    nx_volume_group_update = cfg["nx_volume_group_update"]
    fingerprints = cfg["fingerprints"]

    kernel, data = ed.kernel, ed.data
    for va, word in fingerprints.items():
        if struct.unpack_from("<I", kernel.data, kernel.offset(va, 4))[0] != word:
            raise ValueError(f"APFS handle_mount @ {va:#x} 原指令不符")
    if isa.branch_target(fingerprints[call_update], call_update) != nx_volume_group_update:
        raise ValueError("挂钩点前不是 nx_volume_group_update")

    symbols = {k.lstrip("_"): v for k, v in kernel.symbols().items()}
    missing = [n for n in KPI if n not in symbols]
    if missing:
        raise ValueError(f"内核缺符号: {', '.join(missing)}")
    for name, (at, word) in SETMNT.items():
        if struct.unpack_from("<I", kernel.data, kernel.offset(symbols[name] + at, 4))[0] != word:
            raise ValueError(f"{name} 函数体不符")

    work = Path(ctx.wk("apfs_volume_group_data"))
    objs = kcc.compile_sources([HERE / "apfs_volume_group_data.c", HERE / "apfs_volume_group_data.S"], work)
    code, data_size, _ = kcc.link(objs, 0xfffffff000000000, 0, symbols)
    if data_size:
        raise ValueError("卷组 Data 识别代码不应有可写状态")
    base = allocate_prelink(kernel, len(code), near=site)
    code, _, labels = kcc.link(objs, base, 0, symbols)
    code = bytearray(code)
    labels = {k.lstrip("_"): v for k, v in labels.items()}

    back = labels["hk_vg_data_back"] - base
    if struct.unpack_from("<I", code, back)[0] != NOP:
        raise ValueError("占位 hk_vg_data_back 不是 NOP")
    struct.pack_into("<I", code, back, isa.b(labels["hk_vg_data_back"], return_va))

    hook = isa.cbz(site, labels["hk_vg_data"], 0, x=False)
    struct.pack_into("<I", data, kernel.offset(site, 4), hook)
    off = kernel.offset(base, len(code))
    data[off:off + len(code)] = code


class ApfsVolumeGroupData(KernelStep):
    id = "kc.apfs_volume_group_data"
    feature = "macos"
    note = "APFS 识别根卷组的 Data（互联位、MNTK_SYSTEMDATA）与 VM 卷（swap）"

    def edit(self, ctx, ed):
        return install(ctx, ed)
