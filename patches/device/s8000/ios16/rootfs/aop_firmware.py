"""A9 常开协处理器（AOP）的固件：加速度计、陀螺仪、指南针、气压计都接在它上面，没有固件屏幕就不会跟着转。

内核的 AppleSPUFirmwareService 要固件时，accessoryupdaterd 到个性化 Preboot 的 FUD 目录里按类型（aopf）找。
要本机签过名的，所以用原机 15.8.8 的，不能用 iPad 5 的 16.7.16。
"""
from pathlib import Path

from core import img4
from core.overlay import SourceItem, SourceOverlay
from patches.system.ios16.rootfs.common import personalized_preboot

FIRMWARE = "usr/standalone/firmware/FUD/AOP.img4"


class AopFirmware(SourceOverlay):
    id = "rootfs.aop_firmware"
    feature = "core"
    note = "常开协处理器的固件（运动传感器）"

    def items_for(self, ctx):
        return (SourceItem(source="derive:firmware", dest=f"{personalized_preboot(ctx)}/{FIRMWARE}", op="copy", depends_on_signing=False,
                           mode=0o644, uid=0, gid=0),)

    def derive(self, ctx, name, item):
        output = Path(ctx.wk("AOP.img4"))
        output.write_bytes(img4.personalize(ctx.native_firmware("AOP").read_bytes(), Path(ctx.im4m()).read_bytes()))
        return str(output)
