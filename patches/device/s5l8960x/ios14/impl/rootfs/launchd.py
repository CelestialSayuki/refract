"""J72 iOS 14 的 launchd 缓存（System/Library/xpc/launchd.plist）：改动与 13 的 mrm.py 相同。

14.8 的镜像里没有 AGXCompilerConnection.framework（只有 A8 专用的 -S2A8），它的 XPC 服务要整条登记。
"""
from pathlib import Path
import plistlib

from patches.device.s5l8960x.ios13.impl.rootfs import mrm, opengl
from patches.system.ios13.impl.rootfs.mrm import sign
from patches.system.ios14.impl.rootfs import checkra1n

CACHE = "System/Library/xpc/launchd.plist"
KEYS = ("CFBundleExecutable", "CFBundleIdentifier", "CFBundleName", "XPCService", "CFBundlePackageType", "CFBundleVersion")   # 14 原有条目里的几项


def edit(ctx, cache):
    native, daemons = Path(ctx.mount_rootfs(ctx.native)), cache["LaunchDaemons"]
    if "wifi" in ctx.t["features"]:
        del daemons[mrm.STOCK_WIFI_LOADER]
        daemons["/" + mrm.WIFI_LOADER_PLIST] = plistlib.loads((native / mrm.WIFI_LOADER_PLIST).read_bytes())
    info = plistlib.loads((native / opengl.SERVICE / "Info.plist").read_bytes())
    cache["SystemLibraryTreeState"][f"/{opengl.LIBRARIES[f'{opengl.CONNECTION}/AGXCompilerConnection']}"] = {"_serviceBundles": [{
        "_executablePath": f"/{opengl.SERVICE}/AGXCompilerService", "_infoPlist": {key: info[key] for key in KEYS}}]}
    return cache


def build(ctx):
    cache = edit(ctx, plistlib.loads((Path(ctx.mount_rootfs("j96")) / CACHE).read_bytes()))
    if "checkra1n" in ctx.t["features"]:
        cache["LaunchDaemons"].update(checkra1n.prepare(ctx)["daemons"])
    plist = Path(ctx.wk("launchd-cache")) / "launchd.plist"
    plist.parent.mkdir(parents=True, exist_ok=True)
    return sign(cache, str(plist))
