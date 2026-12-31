"""TrustCache：IPSW 自带的 + 改写层 + 设备层（ports 的 macos_extras）。macOS 12 系统层另加的几件 11 没装。"""
from patches.system.macos12.rootfs import trustcache


def build(ctx):
    return trustcache.build(ctx, ())
