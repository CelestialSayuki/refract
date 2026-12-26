from core.overlay import SourceItem, SourceOverlay
from patches.device.s5l8960x.ios13.impl.rootfs.mrm import build_mrm

DIR = "System/Library/Caches/com.apple.xpc.launchd/"


class LaunchdCache(SourceOverlay):
    id = "rootfs.launchd_cache"
    feature = "core"
    note = "launchd 缓存 mrm.plist：Wi-Fi 换旧加载器、checkra1n 加 SSH 启动项、改名的 OpenGL 库重新登记附带服务"
    items = tuple(SourceItem(source=f"derive:mrm-{kind}", dest=DIR + name, op="copy",
                             depends_on_signing=True, mode=0o644, uid=0, gid=0)
                  for kind, name in (("plist", "mrm.plist"), ("sig", "mrm.plist.sig")))

    def derive(self, ctx, name, item):
        return build_mrm(ctx)[name.removeprefix("mrm-")]
