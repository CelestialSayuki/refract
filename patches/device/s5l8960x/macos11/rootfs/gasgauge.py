"""电量计：iPadOS 14.8（与内核同版）的 AppleHDQGasGauge.plugin，由 UserEventAgent 加载。

内核的 AppleHDQGasGaugeControl 自己不读电量计，要这个插件轮询、再把读数写给 AppleARMPMUCharger；没有它，
电量只是充电器的估算，也没有温度和电流。权限由 fixups.user_event_agent 补。
"""
import plistlib
from pathlib import Path

from patches.device.s5l8960x.macos11.rootfs import common
from patches.system.macos12.rootfs import ios_binary, layer

BUNDLE = "System/Library/UserEventPlugins/AppleHDQGasGauge.plugin"
LIBRARY = f"/{BUNDLE}/AppleHDQGasGauge"
BINARY = f"{BUNDLE}/Contents/MacOS/AppleHDQGasGauge"
SHIM = f"{BUNDLE}/Contents/Frameworks/refract-libsystem.dylib"
SHIM_SOURCE = Path(ios_binary.__file__).with_name("compat") / "gasgauge_compat.c"


@layer.overlay("gasgauge", SHIM_SOURCE, common.__file__, ios_binary.__file__)
def build(ctx, root):
    layer.compile(SHIM_SOURCE, root / SHIM, *common.TARGET, "-dynamiclib", "-install_name", f"/{SHIM}", "-Wl,-reexport-lSystem")
    common.move_library(ctx, LIBRARY, root / BINARY, root.parent / "work",
                        {LIBRARY: f"/{BINARY}", "/usr/lib/libSystem.B.dylib": f"/{SHIM}"})
    info = plistlib.loads((Path(ctx.mount_rootfs("j96")) / BUNDLE / "Info.plist").read_bytes())
    info["LimitLoadToSessionType"] = [info["LimitLoadToSessionType"]]        # macOS 的系统插件写成数组
    plist = root / BUNDLE / "Contents/Info.plist"
    plist.write_bytes(plistlib.dumps(info))
    ios_binary.retarget_plist(plist)
    plist.write_bytes(plistlib.dumps(plistlib.loads(plist.read_bytes()) | {"LSMinimumSystemVersion": "11.0"}))
    return [ios_binary.sign(root / SHIM), ios_binary.sign(root / BINARY)]


class GasGauge(layer.Layer):
    id = "rootfs.gasgauge"
    note = "iPadOS 14.8 的电量计轮询插件（UserEventAgent 加载）"
    build = staticmethod(build)
