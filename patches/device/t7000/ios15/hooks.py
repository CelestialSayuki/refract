"""N56 iOS 15 插进通用流程的步骤（ports/n56.py 的 hooks 指向这里，core 用 ctx.hook(名字, …) 调用）。

15 的 System 不封存（livefs），新 Data 由本工具在建卷当场创建 systembag：建卷前后要核对卷身份，
跨进程靠 layout.json 传递授权。启动组件与 rootfs 并行构建，流程与 13/14/16 相同。
"""

from core import log

INSTALL_STAGES = ("rootfs", "patch-rootfs", "install", "all")


def before_stage(ctx, stage):
    if stage in INSTALL_STAGES:
        from patches.system.ios15.impl.rootfs.system_policy import require_selection
        require_selection(ctx)


def before_system_write(ctx):
    from patches.system.ios15.impl.rootfs.system_policy import before_system_write as check
    check(ctx)


def before_protected_create(ctx):
    from patches.device.t7000.ios15.impl.rootfs.keybag_boot import before_protected_create as check
    check(ctx)


def data_created(ctx, index, uuid):
    # Data 初始化只在这里新建的卷上创建 systembag（keybag_boot.init_data 核对分区号与 UUID）
    ctx._ios15_new_data = {"slice": index, "uuid": uuid}


def volumes_selected(ctx, system, data):
    ctx._ios15_selected_volumes = {"system": system, "data": data}


def save_layout(ctx, layout):
    if getattr(ctx, "_ios15_volume_identity", None):
        layout["volume_identity"] = ctx._ios15_volume_identity
    if getattr(ctx, "_ios15_new_data", None):
        layout["new_data_authorization"] = ctx._ios15_new_data


def restore_layout(ctx, layout):
    token = layout.get("new_data_authorization")
    if token is not None and (not isinstance(token, dict) or not isinstance(token.get("uuid"), str)):
        log.die("Data 创建授权记录损坏，拒绝自动创建 systembag")
    ctx._ios15_new_data = token
    ctx._ios15_volume_identity = layout.get("volume_identity")


def launchd_transforms(ctx):
    """N56 的 launchd 变换，先于 system/ios15 的越狱变换执行。"""
    return {
        'fairplayd': 'patches.device.t7000.ios15.impl.rootfs.fairplayd',
        'companion': 'patches.device.t7000.ios15.impl.rootfs.companion.package',
    }


def launchd_audit(ctx, root, current):
    from patches.device.t7000.ios15.impl.rootfs.keybag_boot import audit_composed_cache
    return audit_composed_cache(root, current)
