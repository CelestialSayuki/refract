"""J72 iOS 15 的 launchd 改动，由 system/ios15 的合成器调用；内容与 14 相同。"""
from patches.device.s5l8960x.ios14.rootfs.launchd_cache import edit as _edit


def prepare(ctx):
    return {}


def launchd_transform(ctx, cache):
    return _edit(ctx, cache)
