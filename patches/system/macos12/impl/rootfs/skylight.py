"""WindowServer 与 IOHIDSystem（macOS IOHIDFamily 的内核 HID 系统；iOS 内核没有）。

1. SkyLight open_event_driver 找不到 IOHIDSystem 就 exit(1)。改走"事件驱动已打开"那条现成分支：
   gEventDriver 留 0，映射 EvGlobals、设通知端口、开事件各自失败只打日志（原代码即非致命）。
2. 参数读写（IOHIDGetParameter/IOHIDSetParameter → IOHIDCopy/SetCFTypeParameter）：连接是 IOHIDSystem
   就走内核，否则改问 HID 事件系统（com.apple.iohideventsystem）。macOS 上这个服务由 WindowServer
   自己托管，而且在建 session 之后才创建；建 session 时 CGSMouseStateCreate 读点击时间 → 主线程等自己，死锁。
   两个"问事件系统"的辅助函数一进来就建参数客户端：改成直接当建失败（返回错误，调用方用默认值）。
   WindowServer 托管的事件系统本身（收触摸/按键）不走这里。
"""
from patches.lib.dyld_cache import patch_words

MOV_X0_0 = 0xD2800000
SITES = (
    # SkyLight：IOIteratorNext 拿不到 IOHIDSystem：cbz w19, 报错退出 → cbz w19, 0x1856e88cc（已打开分支）
    (0x1856E8830, 0x3400A6D3, 0x340004F3),
)


def apply(paths):
    return patch_words(paths, SITES)
