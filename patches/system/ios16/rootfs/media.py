"""16、17 的系统镜像没带的视频编解码器：从原机系统的缓存派生成独立库，VideoToolbox 仍按写死的路径加载它们。"""
from core.patch import Patch
from patches.lib.userland import macho_patch
from patches.system.ios16.rootfs import derive
from patches.system.ios16.rootfs.common import native, put, record, recorded, source, system


class Media(Patch):
    """各芯片继承它，写 id 和 libraries。"""
    layer = "rootfs"
    role = "overlay"
    versions = ("ios16", "ios17")
    requires = ("rootfs.base_stream",)
    libraries = ()

    def signing_inputs(self, ctx):
        return recorded(ctx, "media")

    def apply(self, ctx, art=None):
        src, hashes = source(ctx), {}
        for library, (path, _) in zip(self.libraries, derive.libraries(native(ctx), src, self.libraries, src.out / "media")):
            macho_patch.sign(path, *macho_patch.PAGE_4K, *macho_patch.SHA256)
            hashes[library] = macho_patch.cdhash(path)
            put(ctx.ssh, path, system(ctx) + library)
        record(src, "media", hashes.values())
        ctx.patch_reports[self.id] = hashes
