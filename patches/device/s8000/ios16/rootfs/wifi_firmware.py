"""BCM4350 的 Wi-Fi 固件（C2、C5 两种芯片版本），取自原机 15.8.8。

16 的无线驱动默认跑在 DriverKit 里，不认这一代的固件；ports/ 里给了 wlan.dk=0，用内核里的那份驱动。
"""
from core.patch import Patch
from patches.device.s8000.ios16.rootfs.model_files import layer
from patches.lib.model import hw
from patches.system.ios16.rootfs.common import native, system


class WifiFirmware(Patch):
    id = "rootfs.wifi_firmware"
    layer = "rootfs"
    role = "overlay"
    feature = "wifi"
    requires = ("rootfs.base_stream",)
    note = "本机的 Wi-Fi 固件"

    def apply(self, ctx, art=None):
        system(ctx)
        ctx.ssh.deploy_layer(layer(ctx, "wifi", native(ctx), [f"usr/share/firmware/wifi/{hw(ctx)['wifi_firmware']}*"]))
        ctx.ssh.sync()
