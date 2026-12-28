"""13 的内核按 barbera 名查 B1 固件；板上是别的名字（如 N61 的 tempranillo）时，字节不变另存一份 barbera 名。"""
from core.overlay import SourceItem
from patches.device.t7000.rootfs import wifi_firmware
from patches.lib.model import hw

BASE = "usr/share/firmware/wifi/C-4345__s-B1/"


class WifiFirmware(wifi_firmware.WifiFirmware):
    id = "rootfs.wifi_firmware"

    def items_for(self, ctx):
        prefix = hw(ctx)["wifi_firmware"]
        alias = () if prefix == "barbera" else tuple(
            SourceItem(source="device_s1:" + BASE + name, dest=BASE + name.replace(prefix, "barbera"), op="copy", depends_on_signing=False)
            for name in wifi_firmware.b1_files(ctx))
        return self.items + alias
