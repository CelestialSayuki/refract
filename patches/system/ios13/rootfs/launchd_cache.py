"""13 的 launchd 任务缓存还叫 mrm.plist，属主是 0:80。"""
from patches.shared.rootfs import launchd_cache


class LaunchdCache(launchd_cache.LaunchdCache):
    id = "rootfs.launchd_cache"
    file, owner = "System/Library/Caches/com.apple.xpc.launchd/mrm.plist", "0:80"
