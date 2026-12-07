"""dyld shared cache：Telephony / AVGestalt / GPU / CoreMotion 补丁，按 4K 页重签后写回 System16。"""
import hashlib

from core.patch import Patch
from patches.device.n56.ios16.impl.rootfs import avgestalt, dsc_deploy, dsc_resign, gpu_compat, motion, telephony
from patches.device.n56.ios16.rootfs._common import system


class DyldCache(Patch):
    id = "rootfs.dyld_cache"
    layer = "rootfs"
    role = "overlay"
    requires = ("rootfs.base_stream",)
    note = "dyld cache 补丁 + 4K 页签名（A8 只认 4K 页）"
    # 补丁内容变了断点就失效，重跑 patch-rootfs 时自动重做
    checkpoint_version = hashlib.sha256(repr([m.EDITS for m in (telephony, avgestalt, gpu_compat, motion)])
                                        .encode()).hexdigest()[:16]

    def apply(self, ctx, art=None):
        ctx.patch_reports[self.id] = dict(subcaches=dsc_resign.build())
        dsc_deploy.deploy(ctx.ssh, system(ctx))
