# -*- coding: utf-8 -*-
"""卷卸载后设置目标 System/Data role。"""
from core.apfs import Apfs
from core.patch import Patch


class RootfsSetRoles(Patch):
    id = "rootfs.set_roles"
    layer = "rootfs"
    role = "finalize"
    feature = "core"
    scope = "device"
    requires = ("rootfs.finish",)
    last = True          # apply() 里 installation.close() 卸载 System/Data，必须是 finalize 最后一步
    note = "设置目标 System/Data role"

    def apply(self, ctx, art=None):
        ctx.installation.close()
        mounts = ctx.t["mounts"]
        Apfs(ctx).set_roles({mounts["system_b"]: 1, mounts["data_b"]: 64}, write=not ctx.dry_run,
                            allow_duplicates=ctx.t["volumes"].get("allow_duplicate_roles", False))
