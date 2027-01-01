"""暗唤醒（黑屏）期间有人操作时，转成完全唤醒，不再过 45 秒又睡下去。

定时器、充电结束把机器叫醒时保持黑屏（kc.timer_wake_dark），做完事接着睡。这时按键、碰触控板，powerd 会
报一次用户活动（IOPMrootDomain 用户客户端的 kPMActivityTickle）。Mac 的 reportUserInput 收到就请求完全唤醒
（kStimulusDarkWakeActivityTickle）；iOS 内核编译时去掉了这几行，只剩给 IODisplayWrangler 的那次调用，而 iPad 上没有这个对象。
于是屏幕亮了，内核仍当成暗唤醒，45 秒一到照样睡（pmset -g log："Maintenance Sleep"）。

请求完全唤醒的代码本身还在（evaluatePolicy 的第 5 种情况 → requestFullWake），这里只补上缺的那次调用：没有 IODisplayWrangler、
显卡也不在唤醒目标里时，经 gIOPMWorkLoop->runAction 执行 evaluatePolicy(5, 0)，和旁边的合盖设置是同一种写法。
内核每次唤醒都会清掉 darkWakeExit（0xfffffff007771ca0），所以一次唤醒只提升一次。

依据：0xfffffff007764b34 在 kPMActivityTickle 分支里，x0 是 IOPMrootDomain，[x19, #0xd8] 也是它；
_pendingCapability 在 0x1c0，显卡是第 1 位（requestFullWake 里的同一处判断）。
iPad mini 4 上已验证：RTC 暗唤醒 26 秒后按 Home 键，同一秒转成完全唤醒，过了 45 秒屏幕仍亮着。Air 2 用同一份内核，没有试过。
"""
import struct
from pathlib import Path

from core.assembly import assemble
from patches.lib.epitaxy import isa
from patches.lib.kernel.cave import allocate_hook, allocate_section_padding
from patches.lib.kernel.step import KernelStep

NOP = 0xD503201F
SITE = (0xfffffff007764b34, 0xB4000108)      # cbz x8, 0xfffffff007764b54（x8 = wrangler）
BACK = 0xfffffff007764b50                    # 重新取 x0，接着写 "Wake Type"
EVALUATE = (0xfffffff007776e8c, 0xD10303FF)  # IOPMrootDomain::evaluatePolicy(int stimulus, uint32_t arg)
WORKLOOP = 0xfffffff00786d198                # gIOPMWorkLoop

SOURCE = """
    .text
    .globl hook
hook:
    cbz   x8, absent
wrangler_ret:
    nop
absent:
    ldr   w8, [x0, #0x1c0]
    tbnz  w8, #1, done
    mov   x2, x0
loop_adrp:
    nop
loop_add:
    nop
    ldr   x0, [x9]
    cbz   x0, done
evaluate_adrp:
    nop
evaluate_add:
    nop
    mov   x3, #5
    mov   x4, #0
    mov   x5, #0
    mov   x6, #0
    ldr   x8, [x0]
    ldr   x8, [x8, #0x100]
    blr   x8
done:
done_ret:
    nop
"""


class UserFullWake(KernelStep):
    id = "kc.user_full_wake"
    feature = "macos"
    note = "暗唤醒期间有人操作就完全唤醒（iOS 内核去掉了这次请求，45 秒后照样睡）"

    def edit(self, ctx, ed):
        kernel, data = ed.kernel, ed.data
        for name, (address, old) in (("用户活动站点", SITE), ("evaluatePolicy", EVALUATE)):
            if struct.unpack_from("<I", kernel.read(address, 4))[0] != old:
                raise ValueError(f"{name} {address:#x} 原指令不符")
        source = Path(ctx.wk("user_full_wake.S"))
        source.write_text(SOURCE)
        code, labels = assemble(source, Path(ctx.wk("user_full_wake.o")))
        code = bytearray(code)
        try:
            base = allocate_hook(kernel, len(code))
        except ValueError:
            base = allocate_section_padding(kernel, len(code))

        def put(label, word):
            if struct.unpack_from("<I", code, labels[label])[0] != NOP:
                raise ValueError(f"占位 {label} 不是 NOP")
            struct.pack_into("<I", code, labels[label], word)

        put("wrangler_ret", isa.b(base + labels["wrangler_ret"], SITE[0] + 4))
        put("loop_adrp", isa.adrp(base + labels["loop_adrp"], WORKLOOP, 9))
        put("loop_add", isa.add_lo12(WORKLOOP, 9))
        put("evaluate_adrp", isa.adrp(base + labels["evaluate_adrp"], EVALUATE[0], 1))
        put("evaluate_add", isa.add_lo12(EVALUATE[0], 1))
        put("done_ret", isa.b(base + labels["done_ret"], BACK))
        offset = kernel.offset(base, len(code))
        if any(data[offset:offset + len(code)]):
            raise ValueError("cave 区域不是全零")
        data[offset:offset + len(code)] = code
        struct.pack_into("<I", data, kernel.offset(SITE[0], 4), isa.b(SITE[0], base + labels["hook"]))
