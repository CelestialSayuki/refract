"""蓝牙用户态：本机 16H88 的 BlueTool 与适配 13 XPC 的 bluetoothd（对照 N56 的同名补丁）。

J72 与 N56 的 16H88 bluetoothd、BlueTool 逐字节相同，补丁清单直接复用（构建时核对 sha256）。
NanoRegistry 是给 iPhone 配对手表用的，iPad 不需要。
"""
from core.overlay import SourceItem, SourceOverlay
from patches.system.ios13.impl.rootfs.bluetoothd import build_bluetoothd


class BluetoothUserland(SourceOverlay):
    id = "rootfs.bluetooth_userland"
    feature = "bluetooth"
    note = "从 SystemA 生成 bluetoothd/BlueTool"
    items = (
        SourceItem(source="patch:bluetoothd", dest="usr/sbin/bluetoothd", op="copy",
                   depends_on_signing=True, mode=0o755, uid=0, gid=0),
        SourceItem(source="device_s1:usr/sbin/BlueTool", dest="usr/sbin/BlueTool", op="copy",
                   depends_on_signing=True, mode=0o755, uid=0, gid=0),
    )

    def patch(self, ctx, name, item):
        return build_bluetoothd(ctx)
