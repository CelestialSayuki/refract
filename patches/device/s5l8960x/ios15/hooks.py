"""J72 iOS 15 插进通用流程的步骤：装系统前的核对是通用的，launchd 改动是自己的。"""
from patches.system.ios15.hooks import (  # noqa: F401  core 按名字调用
    before_stage, before_system_write, restore_layout, save_layout, volumes_selected)


def launchd_transforms(ctx):
    return {"agx": "patches.device.s5l8960x.ios15.impl.rootfs.launchd"}
