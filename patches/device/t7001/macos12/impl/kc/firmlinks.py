"""firmlink 编回 iPadOS 15.8.8 J81 内核（xnu-8020.241.44 RELEASE_ARM64_T7000，未编 CONFIG_FIRMLINKS）。

macOS 卷组里系统卷上的 /private、/Library、/Users 等是空目录，APFS 挂 Data 时（setup_rosv_data）和查找时
（get_firmlink_target）按 com.apple.fs.firmlink 找到 Data 上的同名目录，调 vnode_setasfirmlink(源, 目标)。
iOS 内核里它和 vnode_getfirmlink 都是 `mov w0, #ENOTSUP; ret`，struct vnode 也没有 v_fmlink，于是缝不上、
查找停在空目录。这里照 xnu-8020 补齐让系统正确运行需要的部分（逻辑见 firmlinks.c，跳板见 firmlinks.S）：

  vnode_setasfirmlink / vnode_getfirmlink  两个 KPI 桩改成跳到移植版（APFS 经 GOT 调桩地址）
  cache_lookup_path 命中源               换成目标（慢路径由 APFS 的 lookup 自己返回目标，再把源 cache_enter）
  cache_lookup_path 的 ".."               dp 是目标先换成源，/private/.. 回到 /
  build_path_with_parent 起点与上溯      遇到目标换成源：vn_getpath/F_GETPATH/getcwd 给 /private/var/...，
                                          不给 /System/Volumes/Data/private/var/...（BUILDPATH_NO_FIRMLINK 时不换）
  vclean 的 VNODE_UPDATE_PURGEFIRMLINK   回收时摘掉旁路表项、放掉对端引用

没做（启动与路径语义用不到）：build_path 里"目标本身是卷根"的分支（firmlink 目标都是 Data 根下的目录）、
getattrlist 对目标覆盖 ATTR_CMN_PARENTID、源是 VLNK 时的跟随规则（一律交给文件系统）。
v_fmlink 用旁路表（__DATA 段尾 64 项，xnu 补丁可写区之后）代替；v_flag 用 VFMLINKTARGET(bit29) 与未用的 bit30。

地址都是未滑动 VA；FINGERPRINTS 逐字核对原指令（含 C/汇编里用到的结构偏移与寄存器分配），不符就报错。
"""
import struct
from pathlib import Path

from patches.lib import kcc
from patches.lib.cave import allocate_prelink
from patches.lib.kernel import Kernel
from patches.system.macos12.impl.kc.xnu.build import data_slack

IMPL = Path(__file__).parent
NOP = 0xd503201f
B, BL = 0x14000000, 0x94000000

SETAS = 0xfffffff0072f2b34                # vnode_setasfirmlink：mov w0, #45; ret
GETFL = 0xfffffff0072f2b3c                # vnode_getfirmlink：mov w0, #45; ret
VCLEAN = 0xfffffff00730477c               # vclean：VNOP_RECLAIM 后 bl vnode_update_identity(vp, 0, 0, 0, 0, 0x1b)
BP_FIRST = 0xfffffff0072f21a0             # build_path_with_parent：mov x27, x24（vp = first_vp）
BP_WALK = 0xfffffff0072f24bc              # 同上，跨挂载点循环头 ldrb w8, [x27, #0x54]
BP_BREAK = 0xfffffff0072f24f0             # 循环出口：mov w8, #0; mov x20, x9; cbz w8, <外层循环>
CLP_DOTDOT = 0xfffffff0072f3040           # cache_lookup_path：orr w9, w9, #ISDOTDOT
CLP_HIT = 0xfffffff0072f32ec              # 同上，命中后 tbz w8, #4（VISHARDLINK）, CLP_GO
CLP_GO = 0xfffffff0072f3308               # 命中继续：tbnz w28, #15（ISLASTCN）
CLP_MISS = 0xfffffff0072f3450             # vp = NULL; break
VNODE_REF_EXT = 0xfffffff007307a74        # 未导出（vnode_ref 的尾跳目标）
NAMECACHE_LOCK = 0xfffffff00785fef0       # namecache_rw_lock（未导出）

FINGERPRINTS = {
    SETAS: 0x528005a0, SETAS + 4: 0xd65f03c0,
    GETFL: 0x528005a0, GETFL + 4: 0xd65f03c0,
    VCLEAN - 4: 0x52800365,               # mov w5, #0x1b（PARENT|NAME|PURGE|PURGEFIRMLINK）
    VCLEAN: 0x97ffb334,                   # bl vnode_update_identity
    0xfffffff0073047b0: 0x7940b289,       # ldrh w9, [x20, #0x58]          v_lflag
    0xfffffff0073047b4: 0x321c0128,       # orr w8, w9, #0x10              VL_DEAD
    # build_path_with_parent
    0xfffffff0072f2120: 0xaa0603f3,       # mov x19, x6                    w19 = flags
    0xfffffff0072f2188: 0xb0002b60,       # adrp x0, namecache_rw_lock@PAGE
    0xfffffff0072f218c: 0x913bc000,       # add x0, x0, #0xef0
    0xfffffff0072f2198: 0x97fa50eb,       # bl lck_rw_lock_shared
    BP_FIRST: 0xaa1803fb,
    BP_FIRST + 4: 0x39415368,             # ldrb w8, [x27, #0x54]          v_flag（VROOT）
    BP_WALK: 0x39415368,
    BP_WALK + 4: 0x36000188,              # tbz w8, #0, BP_BREAK
    0xfffffff0072f24e8: 0x54fffea1,       # b.ne BP_WALK（回边：BP_WALK 是循环头）
    BP_BREAK: 0x52800008,
    BP_BREAK + 4: 0xaa0903f4,             # mov x20, x9                    x9 = mntpt_end
    # cache_lookup_path
    0xfffffff0072f2ec4: 0xaa0203f6,       # mov x22, x2                    x22 = dp
    0xfffffff0072f2ee8: 0xb0002b60,       # adrp x0, namecache_rw_lock@PAGE（lck_rw_lock_shared 前）
    0xfffffff0072f2eec: 0x913bc000,
    CLP_DOTDOT: 0x32130129,
    CLP_DOTDOT + 4: 0xb90006e9,           # str w9, [x23, #4]
    0xfffffff0072f31f0: 0xb94006fc,       # ldr w28, [x23, #4]             w28 = cn_flags
    0xfffffff0072f32e0: 0xf9402719,       # ldr x25, [x24, #0x48]          x25 = ncp->nc_vp
    0xfffffff0072f32e8: 0x39415b28,       # ldrb w8, [x25, #0x56]          v_flag 高字节（VISHARDLINK）
    CLP_HIT: 0x362000e8,
    CLP_HIT + 4: 0x14000058,              # b CLP_MISS
    CLP_GO: 0x37780a3c,
    0xfffffff0072f330c: 0x7940e328,       # ldrh w8, [x25, #0x70]          v_type（后接 cmp w8, #VDIR）
    CLP_MISS: 0xb94076d8,                 # ldr w24, [x22, #0x74]
}
KPI = ("vnode_setasfirmlink", "vnode_getfirmlink", "vnode_update_identity", "vnode_ref", "vnode_rele_ext",
       "vnode_get", "vnode_put", "vnode_recycle", "cache_purge", "lck_rw_lock_exclusive", "lck_rw_lock_shared",
       "lck_rw_done", "lck_mtx_lock_spin", "lck_mtx_unlock")
SYMBOLS = {"vnode_ref_ext": VNODE_REF_EXT, "namecache_rw_lock": NAMECACHE_LOCK}

# 跳板占位 → 回宿主的地址
BACKS = {"hk_bp_first_back": BP_FIRST + 4, "hk_bp_walk_break": BP_BREAK, "hk_bp_walk_back": BP_WALK + 4,
         "hk_clp_dotdot_back": CLP_DOTDOT + 4, "hk_clp_hit_back": CLP_GO, "hk_clp_hit_miss": CLP_MISS}
# 宿主挂钩点 → (指令, 跳到的标签)
SITES = {SETAS: (B, "refract_vnode_setasfirmlink"), GETFL: (B, "refract_vnode_getfirmlink"),
         VCLEAN: (BL, "refract_fmlink_vclean"), BP_FIRST: (B, "hk_bp_first"), BP_WALK: (B, "hk_bp_walk"),
         CLP_DOTDOT: (B, "hk_clp_dotdot"), CLP_HIT: (B, "hk_clp_hit")}


def _b(op, pc, target):
    delta = target - pc
    if delta % 4 or not -(1 << 27) <= delta < (1 << 27):
        raise ValueError(f"跳不到: {pc:#x}->{target:#x}")
    return op | ((delta >> 2) & 0x3ffffff)


def _target(pc, word):
    imm = word & 0x3ffffff
    return pc + ((imm - (1 << 26) if imm & (1 << 25) else imm) << 2)


def _adrp_add(pc, adrp, add):
    lo = ((adrp >> 29) & 3) | (((adrp >> 5) & 0x7ffff) << 2)
    lo -= (1 << 21) if lo & (1 << 20) else 0
    return (pc & ~0xfff) + (lo << 12) + ((add >> 10) & 0xfff)


def build(ctx, art):
    kernel = Kernel(art)
    word = lambda va: struct.unpack_from("<I", kernel.data, kernel.offset(va, 4))[0]
    for va, w in FINGERPRINTS.items():
        if word(va) != w:
            raise ValueError(f"firmlink 挂钩点 @ {va:#x} 原指令不符")

    symbols = {k.lstrip("_"): v for k, v in kernel.symbols().items()}
    missing = [n for n in KPI if n not in symbols]
    if missing:
        raise ValueError(f"内核缺符号: {', '.join(missing)}")
    if (symbols["vnode_setasfirmlink"], symbols["vnode_getfirmlink"]) != (SETAS, GETFL):
        raise ValueError("vnode_setasfirmlink/getfirmlink 符号与桩地址不符")
    if _target(VCLEAN, word(VCLEAN)) != symbols["vnode_update_identity"]:
        raise ValueError("vclean 挂钩点调用的不是 vnode_update_identity")
    if _target(0xfffffff0072f2198, word(0xfffffff0072f2198)) != symbols["lck_rw_lock_shared"]:
        raise ValueError("build_path 取的不是名字缓存读锁")
    for pc in (0xfffffff0072f2188, 0xfffffff0072f2ee8):
        if _adrp_add(pc, word(pc), word(pc + 4)) != NAMECACHE_LOCK:
            raise ValueError(f"namecache_rw_lock 地址不符 @ {pc:#x}")
    ref = symbols["vnode_ref"]
    if (word(ref), word(ref + 4)) != (0x52800001, 0x52800002) or _target(ref + 8, word(ref + 8)) != VNODE_REF_EXT:
        raise ValueError("vnode_ref 不是 vnode_ref_ext(vp, 0, 0) 的尾跳")
    symbols.update(SYMBOLS)

    work = Path(ctx.wk("firmlinks"))
    objs = kcc.compile_sources([IMPL / "firmlinks.c", IMPL / "firmlinks.S"], work)
    # 旁路表放 __DATA 段尾；kc.macos_xnu 的可写状态从段尾空闲区开头放，这里从末尾往前放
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

    for label, target in BACKS.items():
        at = labels[label] - base
        if struct.unpack_from("<I", code, at)[0] != NOP:
            raise ValueError(f"占位 {label} 不是 NOP")
        struct.pack_into("<I", code, at, _b(B, labels[label], target))

    data = bytearray(kernel.data)
    for va, (op, label) in SITES.items():
        struct.pack_into("<I", data, kernel.offset(va, 4), _b(op, va, labels[label]))
    off = kernel.offset(base, len(code))
    data[off:off + len(code)] = code
    ctx.patch_reports["kc.firmlinks"] = dict(cave=hex(base), code_size=len(code), data=hex(data_base),
                                             data_size=data_size, sites={label: hex(va) for va, (_, label) in SITES.items()})
    out = ctx.wk("kc.firmlinks.raw")
    with open(out, "wb") as f:
        f.write(data)
    return out
