"""firmlink 编回 iOS 15 内核（xnu-8020 未编 CONFIG_FIRMLINKS）。

逻辑见 firmlinks.c，跳板见 firmlinks.S；各机型的未滑动 VA 与指令指纹表由 ports 的 kc_sites 提供。
"""
import struct
from pathlib import Path

from core.patch import Patch
from patches.lib.epitaxy import isa
from patches.lib.kernel import kcc
from patches.lib.kernel.cave import allocate_prelink
from patches.lib.kernel.image import Kernel
from patches.system.macos12.kc.xnu.build import data_slack
from patches.system.macos12.kc import _sites

HERE = Path(__file__).parent
NOP = 0xd503201f
B, BL = isa.b, isa.bl
KPI = ("vnode_setasfirmlink", "vnode_getfirmlink", "vnode_update_identity", "vnode_ref", "vnode_rele_ext",
       "vnode_get", "vnode_put", "vnode_recycle", "cache_purge", "lck_rw_lock_exclusive", "lck_rw_lock_shared",
       "lck_rw_done", "lck_mtx_lock_spin", "lck_mtx_unlock")


def build(ctx, art):
    cfg = _sites.load(ctx, "FIRMLINKS")
    setas, getfl = cfg["setas"], cfg["getfl"]
    vclean = cfg["vclean"]
    bp_first, bp_walk, bp_break = cfg["bp_first"], cfg["bp_walk"], cfg["bp_break"]
    clp_dotdot, clp_hit, clp_go, clp_miss = cfg["clp_dotdot"], cfg["clp_hit"], cfg["clp_go"], cfg["clp_miss"]
    vnode_ref_ext, namecache_lock = cfg["vnode_ref_ext"], cfg["namecache_lock"]
    fingerprints = cfg["fingerprints"]

    backs = {
        "hk_bp_first_back": bp_first + 4, "hk_bp_walk_break": bp_break, "hk_bp_walk_back": bp_walk + 4,
        "hk_clp_dotdot_back": clp_dotdot + 4, "hk_clp_hit_back": clp_go, "hk_clp_hit_miss": clp_miss,
    }
    sites = {
        setas: (B, "refract_vnode_setasfirmlink"), getfl: (B, "refract_vnode_getfirmlink"),
        vclean: (BL, "refract_fmlink_vclean"), bp_first: (B, "hk_bp_first"), bp_walk: (B, "hk_bp_walk"),
        clp_dotdot: (B, "hk_clp_dotdot"), clp_hit: (B, "hk_clp_hit"),
    }

    kernel = Kernel(art)
    word = lambda va: struct.unpack_from("<I", kernel.data, kernel.offset(va, 4))[0]
    for va, w in fingerprints.items():
        if word(va) != w:
            raise ValueError(f"firmlink 挂钩点 @ {va:#x} 原指令不符")

    symbols = {k.lstrip("_"): v for k, v in kernel.symbols().items()}
    missing = [n for n in KPI if n not in symbols]
    if missing:
        raise ValueError(f"内核缺符号: {', '.join(missing)}")
    if (symbols["vnode_setasfirmlink"], symbols["vnode_getfirmlink"]) != (setas, getfl):
        raise ValueError("vnode_setasfirmlink/getfirmlink 符号与桩地址不符")
    if isa.branch_target(word(vclean), vclean) != symbols["vnode_update_identity"]:
        raise ValueError("vclean 挂钩点调用的不是 vnode_update_identity")
    lock_pc = cfg["lock_shared_pc"]
    if isa.branch_target(word(lock_pc), lock_pc) != symbols["lck_rw_lock_shared"]:
        raise ValueError("build_path 取的不是名字缓存读锁")
    for pc in cfg["namecache_pcs"]:
        if isa.address_target(word(pc), word(pc + 4), pc) != namecache_lock:
            raise ValueError(f"namecache_rw_lock 地址不符 @ {pc:#x}")
    ref = symbols["vnode_ref"]
    if (word(ref), word(ref + 4)) != (0x52800001, 0x52800002) or isa.branch_target(word(ref + 8), ref + 8) != vnode_ref_ext:
        raise ValueError("vnode_ref 不是 vnode_ref_ext(vp, 0, 0) 的尾跳")
    symbols.update({"vnode_ref_ext": vnode_ref_ext, "namecache_rw_lock": namecache_lock})

    work = Path(ctx.wk("firmlinks"))
    objs = kcc.compile_sources([HERE / "firmlinks.c", HERE / "firmlinks.S"], work)
    slack, room = data_slack(kernel)
    code, data_size, _ = kcc.link(objs, 0xfffffff000000000, slack, symbols)
    data_base = (slack + room - data_size) & ~0xf
    xnu = ctx.patch_reports.get("kc.macos_xnu")
    low = int(xnu["data"], 16) + xnu["data_size"] if xnu else slack
    if data_base < low:
        raise ValueError(f"firmlink 旁路表 {data_size:#x} 字节放不进 __DATA 段尾（{low:#x} 之后）")
    base = allocate_prelink(kernel, len(code))
    code, _, labels = kcc.link(objs, base, data_base, symbols)
    code = bytearray(code)
    labels = {k.lstrip("_"): v for k, v in labels.items()}

    for label, target in backs.items():
        at = labels[label] - base
        if struct.unpack_from("<I", code, at)[0] != NOP:
            raise ValueError(f"占位 {label} 不是 NOP")
        struct.pack_into("<I", code, at, isa.b(labels[label], target))

    data = bytearray(kernel.data)
    for va, (op, label) in sites.items():
        struct.pack_into("<I", data, kernel.offset(va, 4), op(va, labels[label]))
    off = kernel.offset(base, len(code))
    data[off:off + len(code)] = code
    ctx.patch_reports["kc.firmlinks"] = dict(cave=hex(base), code_size=len(code), data=hex(data_base),
                                             data_size=data_size, sites={label: hex(va) for va, (_, label) in sites.items()})
    out = ctx.wk("kc.firmlinks.raw")
    with open(out, "wb") as f:
        f.write(data)
    return out


class Firmlinks(Patch):
    id = "kc.firmlinks"
    layer = "kc"
    feature = "macos"
    after = ("kc.macos_xnu",)               # 旁路表与 xnu 补丁共用 __DATA 段尾，要知道它用到哪
    note = "firmlink：vnode_setasfirmlink/getfirmlink、名字缓存查找跟随、build_path 反查、回收清理"

    def apply(self, ctx, art):
        return build(ctx, art)
