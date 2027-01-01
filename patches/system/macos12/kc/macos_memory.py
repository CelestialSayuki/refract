"""内存不够时的做法全部照 macOS，不用 iPadOS 的。

两边是同一份 xnu，差别在编译选项 CONFIG_JETSAM、XNU_TARGET_OS_OSX。iPadOS 看可用内存，低于水位线就从低档往高档杀进程，
不管交换区还剩多少；macOS 先压缩、换出，不看可用内存杀进程：

- 有内存压力：只让声明过可以空闲退出的后台服务退出，一秒一个；
- 压缩器或交换区快满：结束压缩内存最大的后台进程，或空闲档里的，或按 App 事先登记的方式挂起、结束它，并通知系统
  （“应用程序内存不足”窗口由此而来）；5 秒最多一次；
- 只有内核自己的内存（zone map）用尽才可能杀空闲档以外的进程；
- 进入 App Nap 的程序归到空闲档，出来时放回去。

iPadOS 独有的那些一并关掉：压缩器抖动、压力持续十分钟、反复重启、文件节点用尽、写文件的队列堵住时杀进程，
以及文件缓存多就先不压缩。水位线在设备树里（dt.memory_thresholds），单进程上限在启动参数里（max_task_pmem=0）。

iOS 版没有编进来的函数在 macos_memory.c 里照源码补上，跳板在 macos_memory.S。两个状态变量用的是只有 iPadOS 那段判断
才写的两个计数，那段已经走不到。
"""
import struct
from pathlib import Path

from patches.lib.epitaxy import isa
from patches.lib.kernel import kcc
from patches.lib.kernel.cave import allocate_hook, allocate_prelink, allocate_section_padding
from patches.lib.kernel.step import KernelStep
from patches.system.macos12.kc import _sites

HERE = Path(__file__).parent
SYMBOLS = {
    "lck_mtx_lock": 0xfffffff00728a6d8, "lck_mtx_unlock": 0xfffffff00728b188, "printf": 0xfffffff007182994,
    "mach_absolute_time": 0xfffffff0072941f4, "delay_for_interval": 0xfffffff007163ec4,
    "task_suspend": 0xfffffff0071a1d28, "knote": 0xfffffff007566e7c, "ledger_get_entries": 0xfffffff00717b360,
    "proc_ref": 0xfffffff007582948, "proc_rele": 0xfffffff007582de0,
    "os_reason_create": 0xfffffff00760d10c, "os_reason_free": 0xfffffff00760d3dc,
    "psignal_sigkill_with_reason": 0xfffffff0075928fc, "memorystatus_do_kill": 0xfffffff00759dfd8,
    "vm_swap_low_on_space": 0xfffffff0071f70a4, "thread_wakeup_prim": 0xfffffff007192268,
    # 变量
    "proc_list_mlock": 0xfffffff007839010, "memorystatus_klist_mutex": 0xfffffff007868e28,
    "memstat_bucket": 0xfffffff0078395b8, "memorystatus_klist": 0xfffffff0078399f8,
    "jetsam_threads": 0xfffffff0078397f0, "active_jetsam_threads": 0xfffffff0077dea28,
    "memorystatus_vm_pressure_level": 0xfffffff0078399e8, "kill_under_pressure_cause": 0xfffffff007868d80,
    "internal_compressed": 0xfffffff0070ce5c8, "freezer_incore_cseg_acct": 0xfffffff0077cdb58,
    "pages_compressed": 0xfffffff007801740, "pages_compressed_incore": 0xfffffff0077ff4b8,
    "pages_compressed_nearing_limit": 0xfffffff0077ff4bc,
    "segments": 0xfffffff0077ff4c0, "segments_swapped": 0xfffffff0077ff4c4,
    "segments_swapped_sparse": 0xfffffff0077ff228, "segments_nearing_limit": 0xfffffff0077ff4c8,
    "swap_files": 0xfffffff0077ff16c, "swap_files_limit": 0xfffffff0077ff168,
    "swap_segments": 0xfffffff0077ff194, "swap_segments_used": 0xfffffff0077ff19c, "swap_hiwater": 0xfffffff0077ff1f0,
    "action_state": 0xfffffff0077fd044, "force_anonymous": 0xfffffff0077fd048,
    # 跳板的去处
    "k_return_swap": 0xfffffff0071ee7f0, "k_scan_next": 0xfffffff0072328e8, "k_want_anonymous": 0xfffffff007233700,
}
# 名字 → (挂钩点, 原指令)，改成跳到 macos_memory.S 的 hk_<名字>
HOOKS = {
    "swap_room": (0xfffffff0071ee588, 0xd0003368),
    "segment_room": (0xfffffff0071f1888, 0xf9400014),
    "idle_exit": (0xfffffff0075a7460, 0xb94e4a68),
    "app_nap": (0xfffffff0071a86dc, 0xd503201f),
    "force_set": (0xfffffff0072345c4, 0xb94043e9),
    "force_background": (0xfffffff007233618, 0xb90033ff),
    "force_pick": (0xfffffff0072336e4, 0x6b0a013f),
    "force_clear": (0xfffffff0072339e4, 0xaa1903e0),
}
# (从, 原指令, 跳到)
BRANCHES = (
    (0xfffffff0071ee51c, 0x94000399, 0xfffffff0071ee798),      # compressor_needs_to_swap：不查抖动
    (0xfffffff007233764, 0xd0002e6c, 0xfffffff0072337b8),      # vps_choose_victim_page：不因文件缓存多就跳过匿名内存
    (0xfffffff00730727c, 0x34003ee0, 0xfffffff0073078a4),      # new_vnode：没有空闲节点，返回下面的 ENFILE
)
# (地址, 原指令, 新指令)
WORDS = (
    (0xfffffff007307278, 0x940a6966, 0x528002f9),              # new_vnode：杀进程 → mov w25, #ENFILE
    (0xfffffff00759e1c8, 0x71003aff, 0x71002aff),              # memorystatus_kill_top_process：zone map 用尽可以杀任何档，
    (0xfffffff00759e1cc, 0x9a890108, 0x9a880128),              #   其他原因只杀空闲档
    (0xfffffff00759b140, 0x3932618d, 0x3932619f),              # memorystatus_init：memorystatus_jld_enabled = 0
    (0xfffffff00759b038, 0xb9058928, 0xb905893f),              # memorystatus_init：App 不设老化档
    (0xfffffff0077dec5c, 1, 0),                                # memorystatus_should_kill_on_sustained_pressure
    # vm_compressor_init 的四个阈值（可用内存 * 10 / 除数），换成 macOS 在 3 GB 以下机器上的。iPadOS 的 20/30/40/60
    # 要等没压缩的内存只剩三分之一才开始换出，压缩器常常先满，交换区几乎空着就要结束进程
    (0xfffffff0071ec780, 0x52800289, 0x52800169),              # 小整理：20 → 11
    (0xfffffff0071ec78c, 0x528003c9, 0x528001a9),              # 开始换出：30 → 13
    (0xfffffff0071ec798, 0x52800509, 0x52800289),              # 换出不再限速：40 → 20
    (0xfffffff0071ec7a4, 0x52800789, 0x52800469),              # 赶上了、停下：60 → 35
    # vm_compressor_set_size：内存里最多放多少页压缩前的内容。iPadOS 是内存的 1 倍，到顶就结束进程，不管交换区空不空；
    # macOS 在 4 GB 以下机器上是 16 倍。只是个计数上限，不多占内存
    (0xfffffff0077b6d08, 0x1a8c2209, 0x531c6d89),              # csel w9, w16, w12, hs → lsl w9, w12, #4（w12 = 内存页数）
)


def _allocate(kernel, size, near):
    for allocate in (allocate_hook, lambda k, n: allocate_prelink(k, n, near=near, reach=1 << 26), allocate_section_padding):
        try:
            return allocate(kernel, size)
        except ValueError:
            pass
    raise ValueError("内核里没有放 macos_memory 的地方")


class MacosMemory(KernelStep):
    id = "kc.macos_memory"
    feature = "macos"
    note = "内存不够时照 macOS：先压缩、换出，不按可用内存杀进程"

    def edit(self, ctx, ed):
        kernel, data = ed.kernel, ed.data
        symbols, hooks, branches, words = _sites.at(ctx, (SYMBOLS, HOOKS, BRANCHES, WORDS))

        def put(va, old, new):
            offset = kernel.offset(va, 4)
            if struct.unpack_from("<I", data, offset)[0] != old:
                raise ValueError(f"原内容不符 @ {va:#x}")
            struct.pack_into("<I", data, offset, new)

        symbols |= {f"k_{name}": site for name, (site, _) in hooks.items()}
        near = hooks["swap_room"][0]
        objs = kcc.compile_sources([HERE / "macos_memory.S", HERE / "macos_memory.c"], Path(ctx.wk("macos_memory")),
                                   cflags=("-Os", "-ffixed-x18"))
        base = _allocate(kernel, len(kcc.link(objs, near & ~0xfff, 0, symbols)[0]), near)
        code, data_size, labels = kcc.link(objs, base, 0, symbols)
        if data_size:
            raise ValueError("macos_memory 不该有可写数据")
        offset = kernel.offset(base, len(code))
        if any(data[offset:offset + len(code)]):
            raise ValueError("cave 区域不是全零")
        data[offset:offset + len(code)] = code
        for name, (site, old) in hooks.items():
            put(site, old, isa.b(site, labels[f"hk_{name}"]))
        for site, old, target in branches:
            put(site, old, isa.b(site, target))
        for va, old, new in words:
            put(va, old, new)
        return dict(cave=hex(base), code_size=len(code))
