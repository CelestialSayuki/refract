"""iOS 15 插进通用流程的步骤（core 用 ctx.hook(名字, …) 调用；各芯片的 hooks 引用这里，再加自己的 launchd 改动）。

15 的 System 不封存（livefs），写入前要核对卷身份和启动组件。
"""

INSTALL_STAGES = ("rootfs", "patch-rootfs", "install", "all")


def before_stage(ctx, stage):
    if stage in INSTALL_STAGES:
        from patches.system.ios15.impl.rootfs.system_policy import require_selection
        require_selection(ctx)


def before_system_write(ctx):
    from patches.system.ios15.impl.rootfs.system_policy import before_system_write as check
    check(ctx)


def volumes_selected(ctx, system, data):
    ctx._ios15_selected_volumes = {"system": system, "data": data}


def save_layout(ctx, layout):
    if getattr(ctx, "_ios15_volume_identity", None):
        layout["volume_identity"] = ctx._ios15_volume_identity


def restore_layout(ctx, layout):
    ctx._ios15_volume_identity = layout.get("volume_identity")
