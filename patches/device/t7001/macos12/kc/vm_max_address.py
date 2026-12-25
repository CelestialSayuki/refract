"""用户态地址空间上限从 63GB 抬到 256GB，并把 GPU Carveout 保留区缩到 16GB。

JavaScriptCore 的 Gigacage（80–96GB 保留映射）和 libmalloc 的 nano zone 在 macOS 上要预留很大一片虚拟地址；
iOS 15 内核（xnu-8020 RELEASE_ARM64_T7000）把 64 位用户 map 的上限定在 MACH_VM_MAX_ADDRESS = 0xFC0000000（63GB），
又在 vm_map_exec 里按表 0x…70ce380 用 FIXED/PROT_NONE 保留两段：
  GPU Carveout    {0x1000000000, 0x6000000000}   64GB–448GB
  commpage nesting {0xFC0000000, 0x40000000}      commpage 嵌套占的根表槽（0xFFFFFC000 在这 1GB 里）
所以 mmap 找不到连续 96GB，用户态只能各打各的补丁（gigacage.py 等）。

0xFC0000000 其实只是上限的封顶值：创建 64 位用户 map 的函数（0x…75f9c70）在没有 arm64_maxoffset 启动参数时，
按物理内存取 0x3D8000000（>3GB）/ 0x2D8000000（>1GB，J81 是这个，11.4GB）/ 0x2A0000000，保留表的两段都在它后面，
靠 vmkf_beyond_max 建在 map 之外，hole 链表更新那三处 max(map_max, 0xFC0000000) 的钳制把它们挡在 hole 更新之外。
第一版只改了钳制，没改这里：钳制抬到 256GB 后，两段保留区落到 map 上限与钳制之间，
update_holes_on_entry_creation 找不到包含它们的 hole，pid 1 启动即 panic（vm_map_store_rb.c:643 Illegal action）。

macOS 的内核（kernelcache.release.mac13g）是同一套机制：保留表里的两项一模一样，MACH_VM_MAX_ADDRESS 换成
0x7FFFFE000000，出现在同样形状的代码里（ldr 全局 → mov x9,#MAX → cmp/csel）。这里照着办：
  0. 建 64 位用户 map 时没有启动参数就直接用 0x4000000000，不再按内存取 11.4GB（照 macOS：全局为 0 取 MACH_VM_MAX_ADDRESS）。
     这样保留表的两段落在 map 之内，走正常的 hole 更新，和 macOS 一样。
  1. 内核里 7 处 `orr xd, xzr, #0xfc0000000`（MACH_VM_MAX_ADDRESS）改成 0x4000000000。
     TCR_EL1 写的是 T0SZ=26（38-bit，256GB），页表本身够用，不用动 TCR；
     pmap 的 L1 索引是 8 位（256 项），0x4000000000 正好是上限。
  2. GPU Carveout 的大小 0x6000000000 → 0x400000000（16GB），起点不变。
     不动 commpage 那一项：commpage 仍占根表第 63 槽，上限抬高后它落在地址空间中间，
     由同一张保留表挡住，mmap 不会落到它上面。
     vm_map_adjusted_size 只把表里的大小加总，缩小只会让可用大小多一点。
  3. arm64_maxoffset 启动参数的合法区间（0x2A0000000–0xFC0000000）没改：它只能调低，默认路径不读它。

上机（2026-12-17，serial=3）：能开到用户态；mmap 64/96/128GB 都成功（落在 0x1400000000，Carveout 之后），
96GB+64GB 同时放得下；不带 gigacage DSC 补丁时 jsc 直接可用。200GB 以上放不下（上限 256GB）。
libmalloc 的 nano zone 要在固定高地址（macOS 是 0x6000_0000_0000 一带）预留，38-bit 空间里不存在，需要 47-bit 才行，不是这个补丁能解决的；
DSC 补丁 impl/rootfs/nanozone.py 让它默认不启用，不再预留、不再打印 abandoned。

没确认：
  - 上限不再随内存缩小后，小内存下的 jetsam/VA 记账有无副作用（macOS 本来就没有这层限制）；
  - A8X 的 AGX 驱动静态看不依赖 Carveout 之外的范围（GPU 用自己的私有地址堆，查到的往用户 task 的映射都不指定地址），没专门上机验证；
  - 7 处里的 3 处 max(x, MAX) 钳制的用途只看了形状，和 macOS 对应站点一致；
  - 效果（Gigacage / nano 能否放下、有无图形异常）只能上机看。
"""
import struct

from core.patch import Patch
from patches.lib.kernel import Kernel

OLD_MAX = 0xFC0000000
NEW_MAX = 0x4000000000
SITES = (
    0xfffffff00720e66c, 0xfffffff00721444c, 0xfffffff00722347c, 0xfffffff007223568,
    0xfffffff0072246ac, 0xfffffff00722485c, 0xfffffff007225dd8,
)
# 建用户 map 的函数里「没有 arm64_maxoffset 时按内存取上限」那段：adrp x8,... ; ldr x8,[x8,#0x1e0] → 直接取 NEW_MAX 跳到调用 vm_map_create
LIMIT_SITE, LIMIT_OLD = 0xfffffff0075f9cd0, (0xF0001228, 0xF940F108)
LIMIT_JOIN = 0xfffffff0075f9d0c
CARVEOUT = 0xfffffff0070ce388                    # vm_reserved_region{名, 起点, 大小}：GPU Carveout 的起点
CARVEOUT_BASE, CARVEOUT_OLD, CARVEOUT_NEW = 0x1000000000, 0x6000000000, 0x400000000


def _orr_xzr(imm, rd):
    """orr xd, xzr, #imm（64 位位掩码立即数）。"""
    for immr in range(64):
        for imms in range(63):
            element = (1 << (imms + 1)) - 1
            rotated = ((element >> immr) | (element << (64 - immr))) & (2 ** 64 - 1) if immr else element
            if rotated == imm:
                return 0xB2000000 | (1 << 22) | (immr << 16) | (imms << 10) | (31 << 5) | rd
    raise ValueError(f"{imm:#x} 不能编码成位掩码立即数")


class VmMaxAddress(Patch):
    id = "kc.vm_max_address"
    layer = "kc"
    feature = "macos"
    requires = ("kc.j81_clean",)
    note = "用户地址空间上限 63GB → 256GB，GPU Carveout 384GB → 16GB（Gigacage、nano zone 能放下）"

    def apply(self, ctx, art):
        kernel = Kernel(art)
        data = bytearray(kernel.data)
        for site in SITES:
            off = kernel.offset(site, 4)
            old = struct.unpack_from("<I", data, off)[0]
            rd = old & 31
            if old != _orr_xzr(OLD_MAX, rd):
                raise ValueError(f"MACH_VM_MAX_ADDRESS 站点 {site:#x} 原指令不符")
            struct.pack_into("<I", data, off, _orr_xzr(NEW_MAX, rd))

        off = kernel.offset(LIMIT_SITE, 8)
        if struct.unpack_from("<II", data, off) != LIMIT_OLD:
            raise ValueError("建用户 map 的内存上限选择代码变化")
        struct.pack_into("<II", data, off, _orr_xzr(NEW_MAX, 2),
                         0x14000000 | (((LIMIT_JOIN - (LIMIT_SITE + 4)) >> 2) & 0x3FFFFFF))

        off = kernel.offset(CARVEOUT, 16)
        base, size = struct.unpack_from("<QQ", data, off)
        if (base, size) != (CARVEOUT_BASE, CARVEOUT_OLD):
            raise ValueError("vm_exec 保留表的 GPU Carveout 项变化")
        struct.pack_into("<Q", data, off + 8, CARVEOUT_NEW)

        out = ctx.wk("kc.vm-max-address.raw")
        with open(out, "wb") as f:
            f.write(data)
        return out
