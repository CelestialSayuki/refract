"""J81 在 16 的相机、相册能力表和相机插件的修正，其余见 device/t7001/rootfs/model_files.py。"""
from patches.device.t7001.rootfs import model_files
from patches.system.ios16.rootfs import avgestalt, h6isp


class ModelFiles(model_files.ModelFiles):
    id = "rootfs.model_files"
    avgestalt = avgestalt

    def cache_edits(self, ctx, cache):
        return super().cache_edits(ctx, cache) + h6isp.cache_edits(cache)
