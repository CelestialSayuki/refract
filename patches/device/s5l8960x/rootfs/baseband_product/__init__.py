"""CommCenter 和 BBUpdater 认 A7 的蜂窝基带（Mav7，radio 1）：都是共享缓存里的改动，各版本缺什么见 ios13.py、ios14.py、ios15.py。"""
from core.overlay import SourceOverlay
from patches.device.s5l8960x.rootfs.baseband_product import ios13, ios14, ios15

RELEASES = {"ios13": ios13, "ios14": ios14, "ios15": ios15}


class BasebandProduct(SourceOverlay):
    id = "rootfs.baseband_product"
    versions = tuple(RELEASES)
    feature = "baseband"
    note = "CommCenter、BBUpdater 认本机的 Mav7 基带"

    def cache_edits(self, ctx, cache):
        return RELEASES[ctx.t["version"]].cache_edits(cache)
