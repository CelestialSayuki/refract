"""dyld shared cache：Telephony / AVGestalt / GPU / CoreMotion 补丁，按 4K 页重签后写回 System16。"""
import hashlib

from core.patch import Patch
from patches.system.ios16.rootfs import avgestalt, dsc_deploy, dsc_resign, gpu_compat, telephony
from patches.system.ios16.rootfs import motion
from patches.system.ios16.rootfs.common import source, system


class DyldCache(Patch):
    id = "rootfs.dyld_cache"
    layer = "rootfs"
    role = "overlay"
    requires = ("rootfs.base_stream",)
    note = "dyld cache 补丁 + 4K 页签名（A8 只认 4K 页）"
    # 补丁内容变了断点就失效，重跑 patch-rootfs 时自动重做。
    checkpoint_version = hashlib.sha256(repr([m.EDITS for m in (telephony, avgestalt, gpu_compat, motion)]).encode()).hexdigest()[:16]

    def replaces(self, ctx):
        # .symbols 只供符号化，dsc_deploy 会删掉（约 590 MB）：写系统时就不写
        from patches.system.ios16.rootfs.dsc_deploy import DIR
        return (f"{DIR}/dyld_shared_cache_arm64.symbols",)

    def apply(self, ctx, art=None):
        from patches.system.ios16.rootfs.common import device_model
        model, src = device_model(ctx), source(ctx)
        ctx.patch_reports[self.id] = dict(model=model, subcaches=dsc_resign.build(model, src))
        dsc_deploy.deploy(ctx.ssh, system(ctx), model, src)
