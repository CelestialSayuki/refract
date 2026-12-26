"""14.8 的 bluetoothd 认 J72，固件下载用本机 16H88 的 BlueTool（自带 BCM4324B5 固件）。"""
from core.overlay import SourceItem, SourceOverlay
from patches.device.s5l8960x.ios14.impl.rootfs.bluetoothd import build_bluetoothd


class Bluetooth(SourceOverlay):
    id = "rootfs.bluetooth"
    feature = "bluetooth"
    note = "bluetoothd 的 J72 机型与本机 BlueTool"
    items = (
        SourceItem(source="patch:bluetoothd", dest="usr/sbin/bluetoothd", op="copy", depends_on_signing=True, mode=0o755, uid=0, gid=0),
        SourceItem(source="device_s1:usr/sbin/BlueTool", dest="usr/sbin/BlueTool", op="copy", depends_on_signing=True, mode=0o755, uid=0, gid=0),
    )

    def patch(self, ctx, name, item):
        return build_bluetoothd(ctx)
