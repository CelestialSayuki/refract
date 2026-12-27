"""J72 iOS 13 的 launchd 缓存：launchd 只启动 mrm.plist 里列出的守护进程，不扫描目录。

wifi：C-4350 用的 wifiFirmwareLoader 换成 12.5.8 的 wifiFirmwareLoaderLegacy（两者匹配同一个驱动对象，只留一个）；
checkra1n：加上 SSH 的启动项；
库附带的 XPC 服务按库文件路径登记（SystemLibraryTreeState）。OpenGL 那套库改了名（opengl.LIBRARIES），要用新名字再登记一遍，
否则 AGXCompilerService 查不到（XPC_ERROR_CONNECTION_INVALID），驱动里现场编译的着色器全部失败，例如时钟图标没有表盘。
"""
import os
import plistlib

from patches.device.s5l8960x.ios13.impl.rootfs import opengl
from patches.system.ios13.impl.rootfs.mrm import sign

WIFI_LOADER = "usr/libexec/wifiFirmwareLoaderLegacy"
WIFI_LOADER_PLIST = "System/Library/LaunchDaemons/com.apple.wifiFirmwareLoaderLegacy.plist"
STOCK_WIFI_LOADER = "/System/Library/LaunchDaemons/com.apple.wifiFirmwareLoader.plist"


def build_mrm(ctx):
    stock = os.path.join(ctx.mount_rootfs("j96"), "System/Library/Caches/com.apple.xpc.launchd/mrm.plist")
    features = ctx.t["features"]
    with open(stock, "rb") as stream:
        cache = plistlib.load(stream)
    daemons = cache["LaunchDaemons"]
    if "wifi" in features:
        del daemons[STOCK_WIFI_LOADER]
        with open(os.path.join(ctx.mount_rootfs(ctx.native), WIFI_LOADER_PLIST), "rb") as stream:
            daemons["/" + WIFI_LOADER_PLIST] = plistlib.load(stream)
    if "checkra1n" in features:
        from patches.system.ios13.impl.rootfs.checkra1n import prepare
        daemons.update(prepare(ctx)["daemons"])
    libraries = cache["SystemLibraryTreeState"]
    for old, new in opengl.LIBRARIES.items():
        if f"/{old}" in libraries:
            libraries[f"/{new}"] = libraries[f"/{old}"]
    plist = ctx.wk("mrm/mrm.plist")
    os.makedirs(os.path.dirname(plist), exist_ok=True)
    return sign(cache, plist)
