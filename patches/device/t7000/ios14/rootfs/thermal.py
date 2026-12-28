"""14.8 的 thermalmonitord 里温控模型接在哪。"""
from patches.device.t7000.rootfs.thermal import thermal
from patches.device.t7000.rootfs.thermal.inline import ThermalProfile


class Thermal(thermal.Thermal):
    id = "rootfs.thermal"
    profile = ThermalProfile(
        version="14.8",
        factory=0x10000bf14,
        factory_create=0x10000c96c,
        input_values=0x1000b1434,
        set_virtual_temperature=0x100032d44,
        gas_getter=0x10000a2d8,
        gas_expected=bytes.fromhex("1f2003d51f2003d5a08a5318"),
    )
