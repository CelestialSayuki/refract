# -*- coding: utf-8 -*-
"""卷卸载后设置目标 System/Data 的 role。只有原机那一对卷（s1/s2，覆盖安装时也是）带 role，别的卷写 0：
原机 15 按 role 找卷，容器里多一对就反复重启。refract 的 iOS 按设备树卷表找卷，不看 role。

macOS（volumes.volume_group）的内核和 apfs_boot_util 靠 role 认卷组，装在哪都要写，连同卷组一起写。"""
from core import apfs as apfs_mod
from core.apfs import Apfs
from core.patch import Patch
from core.slots import ORIGINAL_SLICES


class RootfsSetRoles(Patch):
    id = "rootfs.set_roles"
    layer = "rootfs"
    role = "finalize"
    feature = "core"
    scope = "device"
    after = ("rootfs.finish",)
    last = True          # apply() 里 installation.close() 卸载 System/Data，必须是 finalize 最后一步
    note = "只给原机那一对卷写 System/Data role，其余写 0"

    def apply(self, ctx, art=None):
        if ctx.t["volumes"].get("single_volume"):
            from core import log
            log.log("single_volume：跳过 set_roles（单卷不写 System/Data role）")
            return
        ctx.installation.close()
        mounts = ctx.t["mounts"]
        system, data = mounts["system_b"], mounts["data_b"]
        if ctx.t["volumes"].get("volume_group"):
            # inode 空间在建卷时已切到高位（flow._slot_prepare_volumes），这里补角色、特性位与卷组 UUID
            Apfs(ctx).update_superblocks({
                system: dict(role=1, features_or=apfs_mod.VOLGRP_SYSTEM_INO_SPACE, volume_group=data),
                data: dict(role=0x40, features_or=apfs_mod.VOLGRP_SYSTEM_INO_SPACE, volume_group=data),
            }, write=True)
            return
        Apfs(ctx).update_superblocks({
            system: dict(role=1 if system in ORIGINAL_SLICES else 0),
            data: dict(role=0x40 if data in ORIGINAL_SLICES else 0),
        }, write=True)
