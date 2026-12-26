"""15.8.8 的 bluetoothd 认 J72，固件下载用本机 16H88 的 BlueTool（实现见 impl/rootfs/bluetoothd.py）。"""
from core.overlay import SourceItem, SourceOverlay
from patches.device.s5l8960x.ios15.impl.rootfs.bluetoothd import build_bluetool, build_bluetoothd


class Bluetooth(SourceOverlay):
    id = "rootfs.bluetooth"
    feature = "bluetooth"
    note = "bluetoothd 的 J72 机型与本机 BlueTool"
    items = tuple(SourceItem(source=f"patch:{name}", dest=f"usr/sbin/{dest}", op="copy", depends_on_signing=True,
                             mode=0o755, uid=0, gid=0)
                  for name, dest in (("bluetoothd", "bluetoothd"), ("bluetool", "BlueTool")))

    def patch(self, ctx, name, item):
        return (build_bluetoothd if name == "bluetoothd" else build_bluetool)(ctx)
