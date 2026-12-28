"""task_policy_set 的 TASK_CATEGORY_POLICY 允许自设 role、放行 GRAPHICS_SERVER（WindowServer 连接端口）。"""
from patches.lib.kernel.step import KernelStep
from patches.system.macos12.kc import _sites


class TaskRole(KernelStep):
    id = "kc.task_role"
    feature = "macos"
    note = "task_policy_set 的 TASK_CATEGORY_POLICY 允许自设 role、放行 GRAPHICS_SERVER（WindowServer 连接端口）"

    def edit(self, ctx, ed):
        for va, old, new in _sites.load(ctx, "TASK_ROLE"):
            ed.write(va, old, new)
