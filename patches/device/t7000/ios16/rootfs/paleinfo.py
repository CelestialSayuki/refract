"""paleinfo 助手 /usr/libexec/refract-paleinfo（实现见 patches/device/t7000/ios16/impl/rootfs/paleinfo.py）。"""
from core.jailbreak_mode import selected_mode
from core.patch import Patch
from patches.device.t7000.ios16.impl.rootfs import paleinfo
from patches.device.t7000.ios16.rootfs._common import system


class Paleinfo(Patch):
    id = "rootfs.paleinfo"
    layer = "rootfs"
    role = "overlay"
    feature = "palera1n"
    requires = ("rootfs.base_stream",)
    after = ("rootfs.launchd_cache",)
    note = "paleinfo 助手：内核 AMFI 0x1000 实时导出（照 15）"

    def apply(self, ctx, art=None):
        flags = 0x81 if selected_mode(ctx.t) == "rootful" else 0x82
        ctx.patch_reports[self.id] = paleinfo.deploy(ctx.ssh, system(ctx), flags)
