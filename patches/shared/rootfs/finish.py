"""原机 SEP、Preboot 固件与票据、独立 Data 初始化（systembag + var）。13 要先换 fsck，另有一份。"""
from core.patch import Patch
from patches.shared.rootfs.independent import finish


class Finish(Patch):
    id = "rootfs.finish"
    layer = "rootfs"
    role = "finalize"
    versions = ("ios14", "ios15", "ios16")
    requires = ("rootfs.base_stream", "rootfs.model_files")
    note = "原机 SEP、Preboot 与 Data 初始化"

    def apply(self, ctx, art=None):
        finish(ctx)
