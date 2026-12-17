# -*- coding: utf-8 -*-
"""卷卸载后设置目标 System/Data role；volumes.volume_group 为真时同时写卷组（macOS 的 System/Data 卷组）。"""
from core import apfs as apfs_mod
from core.apfs import Apfs
from core.patch import Patch


class RootfsSetRoles(Patch):
    id = "rootfs.set_roles"
    layer = "rootfs"
    role = "finalize"
    feature = "core"
    scope = "device"
    after = ("rootfs.finish",)
    last = True          # apply() 里 installation.close() 卸载 System/Data，必须是 finalize 最后一步
    note = "设置目标 System/Data role"

    def apply(self, ctx, art=None):
        ctx.installation.close()
        mounts = ctx.t["mounts"]
        system, data = mounts["system_b"], mounts["data_b"]
        if ctx.t["volumes"].get("volume_group"):
            # inode 空间在建卷时已切到高位（flow._slot_prepare_volumes），这里补角色、特性位与卷组 UUID
            Apfs(ctx).update_superblocks({
                system: dict(role=1, features_or=apfs_mod.VOLGRP_SYSTEM_INO_SPACE, volume_group=data),
                data: dict(role=0x40, features_or=apfs_mod.VOLGRP_SYSTEM_INO_SPACE, volume_group=data),
            }, write=not ctx.dry_run)
            return
        Apfs(ctx).set_roles({system: 1, data: 64}, write=not ctx.dry_run,
                            allow_duplicates=ctx.t["volumes"].get("allow_duplicate_roles", False))
