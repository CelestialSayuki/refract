"""iPad mini 2 蜂窝版（J86）。仅 macOS 12.6，实验性，未移植蜂窝数据功能。"""
from ports.s5l8960x import macos12

PORTS = {
    "macos12": {
        **macos12(),
        # 妙控键盘（0x0267）用通用蓝牙 HID 驱动。另加 AppleHSBluetoothDriver 时，连接键盘曾触发内核崩溃。
        "macos_extra_kexts": ["com.apple.driver.IOBluetoothHIDDriver"],
    },
}
