"""bootx 用原生 12MB TZ0，否则睡眠唤醒后 SEP 恢复失败（见 system/macos12 同名文件）。"""
from patches.system.macos12.ibec import tz0_native


class Tz0Native(tz0_native.Tz0Native):
    id = "ibec.tz0_native"
    versions = ("ios16", "ios17")
    feature = "core"
