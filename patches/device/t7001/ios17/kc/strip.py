"""17 的精简清单，见 device/t7001/kc/strip.py。"""
from patches.device.t7001.kc import strip


class Strip(strip.Strip):
    id = "kc.strip"
    keep = (*strip.Strip.keep, "com.apple.driver.AppleBluetoothRemote")
