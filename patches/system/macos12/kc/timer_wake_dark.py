"""睡眠中被定时器、充电结束（和不认保护套时的磁铁）叫醒时不亮屏，做完事接着睡。

iOS 内核（xnu-8020）编译时 gDarkWakeFlags = kDarkWakeFlagPromotionEarly：每次唤醒都当成用户唤醒
（IOPMrootDomain::handlePowerNotification 的 SLEEP_STATE 分支，"Full wake on dark wake promotion boot-arg"），
比较已经被编译器折叠掉，也没有 sysctl 可改。iPad 插着电睡觉约 5 分钟后 RTC 会叫醒一次（pmset -g log："due to rtc"），
macOS 就亮屏，一直亮到熄屏时间。Mac 的默认值不这样：这种唤醒是暗唤醒，30 秒没事就接着睡。

做法：在置 wranglerTickled 之前看 gWakeReasonString。整串正好是 "rtc" 或 "chg_end" 就跳过提升；
按键（menu、hold）、外设、几个原因一起、原因还没写进来（空串）都照旧亮屏。暗唤醒期间按键，macOS 自己会转成完全唤醒。

开关 kernel_ignore_cover 开着时，原因以 halleffect 开头、或正好是 "gpio21"（总和霍尔传感器一起出现，设备树里没有名字）也跳过。
原因按电源管理芯片的顺序拼：acc、usb、hold、menu 都排在 gpio 前面，所以同时按了键的不会被当成只有磁铁。

依据：站点紧跟提升用的字符串引用（0xfffffff007771ce0）；gWakeReasonString = 0xfffffff00786d118，
就是写 "Wake Reason" 属性（0xfffffff007772974）和打印 "system wake events: %s" 时用的缓冲区。
站点之后 w8 立即重写，x9、x10 到 0xfffffff007771d28 的调用为止没有读者。
没确认：这时原因是否总已写好（没写好就和以前一样亮屏）。
"""
import struct
from pathlib import Path

from core.assembly import assemble
from patches.lib.epitaxy import isa
from patches.lib.kernel.cave import allocate_hook, allocate_section_padding
from patches.lib.kernel.step import KernelStep

NOP = 0xD503201F
SITE = (0xfffffff007771ccc, 0xB9400308)      # ldr w8, [x24]
SKIP = 0xfffffff007771cf4                    # 提升之后：startIdleSleepTimer(30 秒)
REASON = 0xfffffff00786d118                  # gWakeReasonString[128]

SOURCE = """
    .text
    .globl hook
hook:
reason_adrp:
    nop
reason_add:
    nop
    ldr   w8, [x9]
    movz  w10, #0x7472
    movk  w10, #0x0063, lsl #16
    cmp   w8, w10
    b.eq  dark
    ldr   x8, [x9]
    movz  x10, #0x6863
    movk  x10, #0x5f67, lsl #16
    movk  x10, #0x6e65, lsl #32
    movk  x10, #0x0064, lsl #48
    cmp   x8, x10
    b.eq  dark
    /* 保护套 */
    ldr   w8, [x24]
full_ret:
    nop
dark:
dark_ret:
    nop
"""

COVER = """
    movz  x10, #0x6168
    movk  x10, #0x6c6c, lsl #16
    movk  x10, #0x6665, lsl #32
    movk  x10, #0x6566, lsl #48
    cmp   x8, x10
    b.eq  dark
    lsl   x8, x8, #8
    movz  x10, #0x6700
    movk  x10, #0x6970, lsl #16
    movk  x10, #0x326f, lsl #32
    movk  x10, #0x0031, lsl #48
    cmp   x8, x10
    b.eq  dark
"""


class TimerWakeDark(KernelStep):
    id = "kc.timer_wake_dark"
    feature = "macos"
    settings = {"kernel_ignore_cover": False}
    note = "定时器、充电结束叫醒时保持黑屏（iOS 内核默认每次唤醒都亮屏）"

    def edit(self, ctx, ed):
        kernel, data = ed.kernel, ed.data
        site, old = SITE
        if struct.unpack_from("<I", kernel.read(site, 4))[0] != old:
            raise ValueError(f"唤醒提升站点 {site:#x} 原指令不符")
        source = Path(ctx.wk("timer_wake_dark.S"))
        source.write_text(SOURCE.replace("    /* 保护套 */\n", COVER if ctx.t.get("kernel_ignore_cover") else ""))
        code, labels = assemble(source, Path(ctx.wk("timer_wake_dark.o")))
        code = bytearray(code)
        try:
            base = allocate_hook(kernel, len(code))
        except ValueError:
            base = allocate_section_padding(kernel, len(code))

        def put(label, word):
            if struct.unpack_from("<I", code, labels[label])[0] != NOP:
                raise ValueError(f"占位 {label} 不是 NOP")
            struct.pack_into("<I", code, labels[label], word)

        put("reason_adrp", isa.adrp(base + labels["reason_adrp"], REASON, 9))
        put("reason_add", isa.add_lo12(REASON, 9))
        put("full_ret", isa.b(base + labels["full_ret"], site + 4))
        put("dark_ret", isa.b(base + labels["dark_ret"], SKIP))
        offset = kernel.offset(base, len(code))
        if any(data[offset:offset + len(code)]):
            raise ValueError("cave 区域不是全零")
        data[offset:offset + len(code)] = code
        struct.pack_into("<I", data, kernel.offset(site, 4), isa.b(site, base + labels["hook"]))
