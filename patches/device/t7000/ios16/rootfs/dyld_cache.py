"""dyld shared cache：Telephony / AVGestalt / GPU / CoreMotion 补丁，按 4K 页重签后写回 System16。"""
import hashlib

from core.patch import Patch
from patches.shared.impl.model import all_models
from patches.system.ios16.impl.rootfs import avgestalt, dsc_deploy, dsc_resign, gpu_compat, telephony
from patches.system.ios16.impl.rootfs import motion
from patches.system.ios16.impl.rootfs.common import source, system


class DyldCache(Patch):
    id = "rootfs.dyld_cache"
    layer = "rootfs"
    role = "overlay"
    requires = ("rootfs.base_stream",)
    note = "dyld cache 补丁 + 4K 页签名（A8 只认 4K 页）"
    # 补丁内容变了断点就失效，重跑 patch-rootfs 时自动重做。
    # 机型名也在哈希里：N56/N61 的 edits 不同，换机型必须重打。
    # READY_MODELS 也要算进去：某机型从"跳过"变成"支持"时 EDITS 没变，但模块集变了，必须重打。
    checkpoint_version = hashlib.sha256(repr([
        [m.EDITS for m in (telephony, avgestalt, gpu_compat, motion)],
        [getattr(m, "N61_EDITS", ()) for m in (telephony, motion)],
        sorted(all_models()),
        sorted(getattr(m, "READY_MODELS", ()) for m in (telephony, motion)),
    ]).encode()).hexdigest()[:16]

    def replaces(self, ctx):
        # .symbols 只供符号化，dsc_deploy 会删掉（约 590 MB）：写系统时就不写
        from patches.system.ios16.impl.rootfs.dsc_deploy import DIR
        return (f"{DIR}/dyld_shared_cache_arm64.symbols",)

    def apply(self, ctx, art=None):
        from patches.system.ios16.impl.rootfs.common import device_model
        model, src = device_model(ctx), source(ctx)
        ctx.patch_reports[self.id] = dict(model=model, subcaches=dsc_resign.build(model, src))
        dsc_deploy.deploy(ctx.ssh, system(ctx), model, src)
