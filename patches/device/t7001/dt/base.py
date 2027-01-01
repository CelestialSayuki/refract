"""J81 在 16、17 内核上用的设备树：原机 15.8.8 的树，只从卷表里去掉原机的 Preboot、Update、Hardware。

树本身不用补：15.8.8 已带 cpu-id、nvram-bank-*、gpio role 等，值由 iPadOS 15 的 iBoot 填。System/Data 的卷号由 dt.boot_volumes 写。
"""
from core.patch import Patch
from patches.lib.devicetree import find_node_by_path, load_jsonc, props, write

KEEP = ("System", "Data")


class Base(Patch):
    id = "dt.base"
    layer = "dt"
    role = "base"
    versions = ("ios16", "ios17")
    note = "原机 15.8.8 设备树，卷表只留本系统的卷"

    def apply(self, ctx, art=None):
        document = load_jsonc(ctx.native_firmware("DeviceTree.jsonc"))
        fstab = find_node_by_path(document["device-tree"], ["filesystems", "fstab"])
        for entry in [e for e in fstab if isinstance(e, list)]:
            own = props(entry)
            if own.get("vol.fs_name") not in KEEP and own.get("vol.fs_spec") is None:
                fstab.remove(entry)
        return write(ctx, document, "DeviceTree.raw")
