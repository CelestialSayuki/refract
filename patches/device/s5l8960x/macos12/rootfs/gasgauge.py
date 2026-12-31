"""电量计与充电提示音。

内核的 AppleHDQGasGaugeControl 自己不读电量计：iPadOS 上由 UserEventAgent 加载的 AppleHDQGasGauge.plugin 轮询，
再把读数写给 AppleARMPMUCharger。没有它，充电器只在开机时估算一次电量（CapacityEstimated），没有电压、电流、温度，
powerd 报零容量，电量一直停在开机时的值。

- 插件从 iPadOS 15.8.8（J96，和内核里的驱动同一版）缓存派生，libSystem 换成 gasgauge_compat.c 的桩库；
- UserEventAgent 加 com.apple.gasgauge.user-access-device，否则开不了电量计的用户客户端；
- PowerChime 没有 AppleSMC 时不再断言崩溃，见 powerchime.py。
只给热管理报电池温度的 AppleHDQGasGaugeHID.plugin 没搬：它要改 WindowServer 的权限，而这里还没有温控模型会用它。
"""
import plistlib
import shutil
from pathlib import Path

from patches.lib.userland import arm64e
from patches.system.macos12.rootfs import ios_binary, layer, powerchime, userland

SOURCE = "j96"
IOS_CACHE = "System/Library/Caches/com.apple.dyld/dyld_shared_cache_arm64"
MAC_CACHE = "System/Library/dyld/dyld_shared_cache_arm64e"
BUNDLE = "System/Library/UserEventPlugins/AppleHDQGasGauge.plugin"
LIBRARY = f"/{BUNDLE}/AppleHDQGasGauge"
BINARY = f"{BUNDLE}/Contents/MacOS/AppleHDQGasGauge"
SHIM = f"{BUNDLE}/Contents/Frameworks/refract-libsystem.dylib"
SHIM_SOURCE = Path(powerchime.__file__).with_name("compat") / "gasgauge_compat.c"
AGENT = "usr/libexec/UserEventAgent"
ENTITLEMENTS = ["com.apple.gasgauge.user-access-device"]
A7 = "-mcpu=apple-a7"                              # layer.CLANG 默认按 A8 生成


def _plugin(ctx, root, work):
    from patches.lib.userland.dsc_derive.toolchain import setup
    setup()
    from patches.lib.userland.dsc_derive import derive
    from patches.lib.userland.dsc_derive.cache import CacheIndex

    ios, mac = Path(ctx.mount_rootfs(SOURCE)), Path(ctx.mount_userland())
    shim = layer.compile(SHIM_SOURCE, root / SHIM, A7, "-dynamiclib", "-install_name", f"/{SHIM}", "-Wl,-reexport-lSystem")
    hashes = [ios_binary.sign(shim)]

    with CacheIndex(ios / IOS_CACHE) as source, CacheIndex(mac / MAC_CACHE) as target:
        real = set(target.images)
        mapping = {load["path"]: ios_binary.mac_path(load["path"], real, {LIBRARY}) for load in source.images[LIBRARY].loads}
        for dep, path in mapping.items():
            if dep not in real and dep != LIBRARY:
                target.images[dep] = target.images[path]
        extracted = derive.extract(source, LIBRARY, work / "extracted")
        entry = derive.build_one(LIBRARY, extracted, work / "libraries", work, source, target, derive.Resolver(source),
                                 nearest_export=True)
    binary = root / BINARY
    binary.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(work / "libraries" / LIBRARY.lstrip("/"), binary)
    moved = {path: path for path in entry["runtime"].get("moved_to", ())}
    ios_binary.retarget(binary, {**moved, **mapping, LIBRARY: f"/{BINARY}", "/usr/lib/libSystem.B.dylib": f"/{SHIM}"})
    binary.chmod(0o755)

    info = plistlib.loads((ios / BUNDLE / "Info.plist").read_bytes())
    if isinstance(info.get("LimitLoadToSessionType"), str):        # macOS 的系统 UEA 插件写成数组
        info["LimitLoadToSessionType"] = [info["LimitLoadToSessionType"]]
    (root / BUNDLE / "Contents/Info.plist").write_bytes(plistlib.dumps(info))
    ios_binary.retarget_plist(root / BUNDLE / "Contents/Info.plist")
    for name in ("extracted", "libraries"):
        shutil.rmtree(work / name, ignore_errors=True)
    return [*hashes, ios_binary.sign(binary)]


def _edited(ctx, root, rel, edit):
    data = bytearray((userland.out_dir(ctx) / rel).read_bytes())
    edit(data)
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    (root / rel).write_bytes(data)
    (root / rel).chmod(0o755)
    return [digest.hex() for digest, _ in arm64e.rehash_macho(data)]


@layer.overlay(lambda ctx: f"macos-{ctx.native}-gasgauge", SHIM_SOURCE, powerchime.__file__, ios_binary.__file__)
def build(ctx, root):
    hashes = _plugin(ctx, root, root.parent)
    hashes += _edited(ctx, root, AGENT, lambda data: arm64e.add_entitlements(data, ENTITLEMENTS))
    for rel in powerchime.PATCHES:
        hashes += _edited(ctx, root, rel, lambda data, rel=rel: powerchime.apply(rel, data))
    return hashes


class GasGauge(layer.Layer):
    id = "rootfs.gasgauge"
    note = "iPadOS 15 的电量计轮询插件（UserEventAgent 加载）；PowerChime 没有 AppleSMC 时不崩"
    build = staticmethod(build)
