"""手指碰到 Touch ID 传感器不再点亮已熄灭的屏幕。

内核的 AppleMesaShim 在手指碰到传感器时发 HID 生物识别事件（类型 29），不管指纹认不认得。WindowServer 里的
IOHIDNXEventTranslatorSessionFilter::displayStateFilter 按事件的电源策略决定要不要报用户活动：0 不报，1 屏幕亮着才报，
2 总是报（会点亮屏幕）。这类事件是 2，所以熄屏时轻碰 Home 键屏幕就亮（pmset -g log 里是 AppleMesaShim eventType:29）。
这里把类型 29 的策略改成 1：亮屏时照旧算活动，熄屏后要按键才亮，和 iPad 一样。

函数开头有两个 nop：去掉第一个，把中间 18 条指令上移一格（PC 相对的重算），空出的两格放
    cmp   w27, #29            ; 事件类型
    csinc x25, x25, xzr, ne   ; 是 29 就把策略改成 1
后面到下一次比较之前没有指令读写标志位。
"""
import struct

FIRST = 0x407C                          # bundle 的 VA 从 0 起，等于文件偏移
OLD = (0xD503201F, 0x580420C8, 0xF9400108, 0xF81983A8, 0xAA0203E0,
       0x52800021, 0x940018C7, 0xAA0003F9, 0xAA1803E0, 0x940018C8,
       0xF90017E0, 0xAA1803E0, 0x940018CD, 0xAA0003FB, 0xAA1803E0,
       0x940018C6, 0xAA0003FA, 0x940019A4, 0x10065028, 0xD503201F)
TAIL = (0x7100777F, 0x9A9F1739)         # cmp w27, #29; csinc x25, x25, xzr, ne


def _moved_up(word):
    """指令上移 4 字节后，PC 相对的立即数加 4，目标不变。"""
    if word >> 26 == 0x25:                                      # bl
        return word & 0xFC000000 | (word + 1) & 0x3FFFFFF
    if word & 0xFF000000 == 0x58000000:                         # ldr x, 字面量
        return word & ~(0x7FFFF << 5) | ((word >> 5) + 1 & 0x7FFFF) << 5
    if word & 0x9F000000 == 0x10000000:                         # adr
        return word & ~(0x7FFFF << 5) | ((word >> 5) + 1 & 0x7FFFF) << 5
    return word


NEW = (*(_moved_up(word) for word in OLD[1:-1]), *TAIL)


def session_filter(data):
    if struct.unpack_from(f"<{len(OLD)}I", data, FIRST) != OLD:
        raise ValueError("IOHIDNXEventTranslatorSessionFilter 不是 21G115 版本")
    struct.pack_into(f"<{len(NEW)}I", data, FIRST, *NEW)


FIXUPS = {"System/Library/HIDPlugins/IOHIDNXEventTranslatorSessionFilter.plugin/Contents/MacOS/"
          "IOHIDNXEventTranslatorSessionFilter": session_filter}
