"""macOS 11.6 的 IOHIDSystem、Sandbox 等 kext 搬进 14.8 内核，做法见 system/macos12/kc/kextport。蓝牙驱动也从 macOS 搬（kc.bluetooth）。"""
from patches.system.macos12.kc.kextport import kextport

SKIP = ("com.apple.driver.mDNSOffloadUserClient",)      # 14 自带 -Embedded 版，类同名，两份会 panic
EXTRA = ("com.apple.iokit.IOBluetoothPacketLogger", "com.apple.iokit.IOBluetoothHostControllerTransport",
         "com.apple.iokit.IOBluetoothHostControllerUARTTransport")


class Kextport(kextport.Kextport):
    id = "kc.kextport"

    def build(self, ctx, source, work):
        from patches.system.macos12.kc.kextport.build import build
        return build(source, work, ctx.derived("mac_kernel"), skip=SKIP, extra=EXTRA)
