"""原机 15.8.8 的设备树，卷表直接用它自己的：xART、Hardware、Baseband-Data 等和原机共用，按角色找。

去掉 Preboot：原机的那个卷会盖住 System 上的 /private/preboot，cryptex 就在那里。
"""
from patches.lib.devicetree import find_node_by_path, load_jsonc, props, write
from patches.shared.dt import base


class Base(base.Base):
    id = "dt.base"
    note = "原机设备树，不挂原机的 Preboot"

    def apply(self, ctx, art=None):
        document = load_jsonc(ctx.native_firmware("DeviceTree.jsonc"))
        fstab = find_node_by_path(document["device-tree"], ["filesystems", "fstab"])
        fstab.remove(next(e for e in fstab if isinstance(e, list) and props(e)["vol.fs_name"] == "Preboot"))
        return write(ctx, document, "DeviceTree.raw")
