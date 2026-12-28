"""13.7 的 thermalmonitord 里温控模型接在哪。"""
from patches.device.t7000.rootfs.thermal import thermal
from patches.device.t7000.rootfs.thermal.inline import ThermalProfile


class Thermal(thermal.Thermal):
    id = "rootfs.thermal"
    profile = ThermalProfile(
        version="13.7",
        factory=0x10000b994,
        factory_create=0x10000c238,
        input_values=0x1000974d0,
        set_virtual_temperature=0x10002aaec,
        gas_getter=0x10000a230,
        gas_expected=bytes.fromhex("1f2003d51f2003d5c0944618"),
    )
