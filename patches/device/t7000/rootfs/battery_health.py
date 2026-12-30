"""iPhone 6 / 6 Plus 的电池健康度，见 shared/rootfs/battery_health.py。电量计固件够新的不受影响。"""
from patches.shared.rootfs import battery_health


class BatteryHealth(battery_health.BatteryHealth):
    id = "rootfs.battery_health"
