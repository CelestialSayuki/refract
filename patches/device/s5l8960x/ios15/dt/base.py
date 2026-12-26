"""J72 原机树 + iOS 15 内核要的属性 + J97 15.8.8 的卷表。"""
from patches.device.s5l8960x.impl.dt import tree


class DeviceTree(tree.DeviceTree):
    version = 15
    note = "J72 设备树，iOS 15"
