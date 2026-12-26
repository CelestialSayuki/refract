"""launchd 缓存：Wi-Fi 换旧加载器，登记旧显卡编译服务（实现见 impl/rootfs/launchd.py）。"""
from core.overlay import SourceItem, SourceOverlay
from patches.device.s5l8960x.ios14.impl.rootfs import launchd


class LaunchdCache(SourceOverlay):
    id = "rootfs.launchd_cache"
    feature = "core"
    note = "launchd 缓存 launchd.plist"
    items = tuple(SourceItem(source=f"derive:{kind}", dest=launchd.CACHE + suffix, op="copy", depends_on_signing=True, mode=0o644, uid=0, gid=0)
                  for kind, suffix in (("plist", ""), ("sig", ".sig")))

    def derive(self, ctx, name, item):
        return launchd.build(ctx)[name]
