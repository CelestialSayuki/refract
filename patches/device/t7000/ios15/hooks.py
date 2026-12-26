"""N56、N61 iOS 15 插进通用流程的步骤（ports 的 hooks 指向这里）。"""
from patches.system.ios15.hooks import (  # noqa: F401  core 按名字调用
    before_stage, before_system_write, restore_layout, save_layout, volumes_selected)


def launchd_transforms(ctx):
    """N56 的 launchd 变换，先于 system/ios15 的越狱变换执行。"""
    return {
        'a8_parts': 'patches.device.t7000.rootfs.a8_parts',
    }
