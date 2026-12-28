"""Build and sign a thermal daemon with Apple's native N56 model."""
from pathlib import Path

from patches.device.t7000.rootfs.thermal.inline import ThermalProfile, embed
from patches.device.t7000.rootfs.thermal.macho import Image

DAEMON = "usr/libexec/thermalmonitord"
SENSOR_WRITER = bytes.fromhex("f44fbea9fd7b01a9fd430091f30301aaf40300aae20301aa03008052")
FACTORY_PROLOGUE = bytes.fromhex("f44fbea9fd7b01a9fd430091f30300aa020400f9081040b9")
PROFILES = {
    "ios13": ThermalProfile(
        version="13.7",
        factory=0x10000b994,
        factory_create=0x10000c238,
        input_values=0x1000974d0,
        set_virtual_temperature=0x10002aaec,
        gas_getter=0x10000a230,
        gas_expected=bytes.fromhex("1f2003d51f2003d5c0944618"),
    ),
    "ios14": ThermalProfile(
        version="14.8",
        factory=0x10000bf14,
        factory_create=0x10000c96c,
        input_values=0x1000b1434,
        set_virtual_temperature=0x100032d44,
        gas_getter=0x10000a2d8,
        gas_expected=bytes.fromhex("1f2003d51f2003d5a08a5318"),
    ),
}


def build(source, output, profile):
    """返回改好、还没签名的程序。"""
    data = bytearray(Path(source).read_bytes())
    image = Image(data)
    for address, expected, name in (
        (profile.set_virtual_temperature, SENSOR_WRITER, "sensor writer"),
        (profile.gas_getter, profile.gas_expected, "sensor array"),
        (profile.factory, FACTORY_PROLOGUE, "model factory"),
    ):
        offset = image.offset(address)
        if data[offset:offset + len(expected)] != expected:
            raise ValueError(f"{profile.version} thermal {name} differs")
    return embed(data, output, profile)
