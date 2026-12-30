"""A7 iPad 的电池健康度，见 shared/rootfs/battery_health.py。"""
from patches.shared.rootfs import battery_health


class BatteryHealth(battery_health.BatteryHealth):
    id = "rootfs.battery_health"
