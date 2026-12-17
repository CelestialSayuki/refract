"""CPU 负载按用户态/内核态分账：top / 活动监视器的 % sys 不再恒为 0。

iOS 内核（xnu-8020 RELEASE_ARM64_T7000）编译时关了 precise_user_kernel_time（CONFIG_SKIP_PRECISE_USER_KERNEL_TIME）：
  - 全局开关在 __common（0xfffffff0077fa938，零填充，没有任何写者），只有 4 处读；
    为 0 时 processor_info / host_statistics 把 system_state 并进 USER、SYSTEM 填 0，thread_read_times 同理；
  - EL0 进出内核的 timer_state_event_{user_to_kernel,kernel_to_user} 不存在：全内核没有任何代码把
    processor->current_state 设成 user_state，线程切换时 thread_timer 固定设为 &thread->system_timer。
所以只置开关会把结果反过来（全算 sys），必须同时补进出钩子。

做法：
  1. 4 处开关读改成 mov #1（0x183054/0x18f5c4 线程切入时复制进 thread+0x29c，0x184568 processor_info，
     0x16bc04 host_statistics），不依赖运行时写全局；
  2. 钩子 A：EL0 异常（同步/IRQ/FIQ/SError 都汇入 0x13142c 保存代码）保存完状态后、清寄存器前，
     把 processor->current_state 换成 system_state、thread_timer 换成 thread->system_timer；
  3. 钩子 B：回用户态路径（AST 处理完、中断已屏蔽、eret 前）反向换成 user_state / thread->user_timer。
两个钩子都是纯直线代码，不用栈、不调函数；计时读法同 mach_absolute_time（0xfffffff0072941f4）：
tpidr_el1+0x188 是 cpu_data，[cpu_data+0x58] 是时基偏移，isb 后读 cntvct_el0 并重读偏移，变了就重来。

偏移依据（静态推断，无符号）：processor（= master_processor 0xfffffff0077f3868 + [thread+0x180]）
+0x4c0 idle_state、+0x4d0 system_state、+0x4e0 user_state、+0x4f0 current_state、+0x4f8 thread_timer；
计时器 {tstamp, all_bits}；timer_stop = all_bits += now - tstamp，timer_start = tstamp = now（与线程切换
0x18f750 处一致）；thread+0x230 system_timer、+0x2a0 user_timer、+0x29c precise 标志。

已核对：
  - 钩子 A 位置 0x1314e4 只有 SPSR.M[3:2]==0（EL0）才会到；此时 x2..x30、q0..q31、elr/spsr/fpsr/fpcr/far/esr
    都已存进状态（0x13142c..0x1314d4），后面是清零序列。x0=状态指针、x1=处理函数、x25=fpcr 仍要用，cave 只动 x2..x10。
  - 钩子 B 位置 0x131848 在 EL0 返回路径（内核返回在 0x1317a8 已分流），之后所有通用寄存器都从状态重新加载
    （0x1318d4..0x131984），仍要用的只有 x3（tpidr_el1）与 x21（状态指针），cave 只动 x0、x4..x10。
  - 全内核唯一的 eret 是 0x1319b0；没有别的回用户路径。
  - processor+0x500（kernel_timer）：全内核没有读者（读 +0x500 的位置都是别的结构），只有线程切入/初始化写，钩子不碰。
没确认：
  - 字段含义靠 thread_read_times / 线程切换 / idle 进出 / processor_info 的代码互相印证，没有符号；
  - tpidr_el1+0x188 这里当 cpu_data 用（mach_absolute_time 同样读它的 +0x58），不是 commpage 指针；
  - 已发生过的 thread->precise 取值依赖线程每次切入时复制（本补丁让它恒为 1），没有走切入路径的线程不会进用户态；
  - 效果（sys 占比是否合理、有无负数/反转）只能上机看。
"""
import struct
from pathlib import Path

from core.assembly import assemble
from core.patch import Patch
from patches.lib.cave import allocate_hook, allocate_section_padding
from patches.lib.kernel import Kernel

NOP = 0xD503201F
MASTER_PROCESSOR = 0xfffffff0077f3868

# 开关读：站点、原指令、目标寄存器
SWITCH_READS = (
    (0xfffffff007183054, 0xB9493929, 9),    # ldr w9,  [x9, #0x938]  线程切入（thread_invoke）
    (0xfffffff00718f5c4, 0xB9493908, 8),    # ldr w8,  [x8, #0x938]  线程切入（thread_dispatch）
    (0xfffffff007184568, 0xB9493909, 9),    # ldr w9,  [x8, #0x938]  processor_info CPU_LOAD_INFO
    (0xfffffff00716bc04, 0xB949398F, 15),   # ldr w15, [x12, #0x938] host_statistics HOST_CPU_LOAD_INFO
)
HOOK_A = (0xfffffff0071314e4, 0xD2800002)   # mov x2, #0       EL0 异常：状态已保存，清寄存器前
HOOK_B = (0xfffffff007131848, 0xD2A00600)   # mov x0, #0x300000 EL0 返回：eret 前

# {name} 取 mach_absolute_time 同款读法；x7 = now，x8 = processor
_NOW = """
    ldr   x5, [x{cpu}, #0x58]
1:  mov   x6, x5
    isb
    mrs   x7, cntvct_el0
    ldr   x5, [x{thr}, #0x188]
    ldr   x5, [x5, #0x58]
    cmp   x5, x6
    b.ne  1b
    add   x7, x7, x6
    ldr   x8, [x{thr}, #0x180]
{name}_adrp:
    nop
{name}_add:
    nop
    add   x8, x8, x9
"""
_STOP = """
    ldr   x9, [x8, #{timer}]
    ldp   x10, x6, [x9]
    sub   x10, x7, x10
    add   x10, x10, x6
    str   x10, [x9, #8]
"""

SOURCE = """
    .text
    .globl precise_a
precise_a:
    mrs   x2, tpidr_el1
    ldr   w3, [x2, #0x29c]
    cbz   w3, 2f
    ldr   x4, [x2, #0x188]
""" + _NOW.format(name="a", cpu=4, thr=2) + _STOP.format(timer="0x4f0") + """
    add   x9, x8, #0x4d0
    str   x9, [x8, #0x4f0]
    str   x7, [x9]
""" + _STOP.format(timer="0x4f8") + """
    add   x9, x2, #0x230
    str   x9, [x8, #0x4f8]
    str   x7, [x9]
2:  mov   x2, #0
a_ret:
    nop

    .globl precise_b
precise_b:
    ldr   w0, [x3, #0x29c]
    cbz   w0, 2f
    ldr   x4, [x3, #0x188]
""" + _NOW.format(name="b", cpu=4, thr=3) + _STOP.format(timer="0x4f0") + """
    add   x9, x8, #0x4e0
    str   x9, [x8, #0x4f0]
    str   x7, [x9]
""" + _STOP.format(timer="0x4f8") + """
    add   x9, x3, #0x2a0
    str   x9, [x8, #0x4f8]
    str   x7, [x9]
2:  mov   x0, #0x300000
b_ret:
    nop
"""


def _b(pc, target):
    delta = target - pc
    if delta % 4 or not -(1 << 27) <= delta < (1 << 27):
        raise ValueError(f"b 不可达 {pc:#x} -> {target:#x}")
    return 0x14000000 | ((delta >> 2) & 0x3ffffff)


def _adrp(pc, target, rd):
    pages = ((target & ~0xfff) - (pc & ~0xfff)) >> 12
    return 0x90000000 | ((pages & 3) << 29) | (((pages >> 2) & 0x7ffff) << 5) | rd


def _add(rd, rn, imm):
    return 0x91000000 | (imm << 10) | (rn << 5) | rd


class PreciseCpuTime(Patch):
    id = "kc.precise_cpu_time"
    layer = "kc"
    feature = "macos"
    requires = ("kc.j81_clean",)
    note = "补 EL0 进出内核的 user/system 计时切换并开 precise_user_kernel_time（% sys 不再恒为 0）"

    def apply(self, ctx, art):
        kernel = Kernel(art)
        data = bytearray(kernel.data)

        source = Path(ctx.wk("precise_cpu_time.S"))
        source.write_text(SOURCE)
        code, labels = assemble(source, Path(ctx.wk("precise_cpu_time.o")))
        labels = {k: v for k, v in labels.items() if not k.startswith("$")}
        code = bytearray(code)
        try:
            base = allocate_hook(kernel, len(code))
        except ValueError:
            base = allocate_section_padding(kernel, len(code))

        for name, (site, old) in (("a", HOOK_A), ("b", HOOK_B)):
            if struct.unpack_from("<I", kernel.read(site, 4))[0] != old:
                raise ValueError(f"EL0 {'进入' if name == 'a' else '返回'}钩子点 {site:#x} 原指令不符")
            for label, word in ((f"{name}_adrp", None), (f"{name}_add", None), (f"{name}_ret", None)):
                if struct.unpack_from("<I", code, labels[label])[0] != NOP:
                    raise ValueError(f"占位 {label} 不是 NOP")
            at = labels[f"{name}_adrp"]
            struct.pack_into("<I", code, at, _adrp(base + at, MASTER_PROCESSOR, 9))
            struct.pack_into("<I", code, labels[f"{name}_add"], _add(9, 9, MASTER_PROCESSOR & 0xfff))
            ret = labels[f"{name}_ret"]
            struct.pack_into("<I", code, ret, _b(base + ret, site + 4))

        for site, old, _ in SWITCH_READS:
            if struct.unpack_from("<I", kernel.read(site, 4))[0] != old:
                raise ValueError(f"precise_user_kernel_time 读取点 {site:#x} 原指令不符")

        off = kernel.offset(base, len(code))
        if any(data[off:off + len(code)]):
            raise ValueError("cave 区域不是全零")
        data[off:off + len(code)] = code
        for site, old, rd in SWITCH_READS:
            struct.pack_into("<I", data, kernel.offset(site, 4), 0x52800020 | rd)   # mov w<rd>, #1
        struct.pack_into("<I", data, kernel.offset(HOOK_A[0], 4), _b(HOOK_A[0], base + labels["precise_a"]))
        struct.pack_into("<I", data, kernel.offset(HOOK_B[0], 4), _b(HOOK_B[0], base + labels["precise_b"]))

        out = ctx.wk("kc.precise-cpu-time.raw")
        with open(out, "wb") as f:
            f.write(data)
        return out
