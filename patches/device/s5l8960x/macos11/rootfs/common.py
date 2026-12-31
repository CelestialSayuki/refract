"""这一层共用的：A7 + macOS 11 的编译参数、从共享缓存搬库。"""
from pathlib import Path

from patches.system.macos12.rootfs import ios_binary, userland

MACOS_MIN = 0x000b0000
# 接在 layer.CLANG 后面，覆盖那里的机型和最低版本。REFRACT_MACOS11 打开共用源码里只给 11 用的部分；kIOMainPortDefault 是 12 才有的名字
TARGET = ("-mcpu=apple-a7", "-mmacosx-version-min=11.0", "-Wl,-no_fixup_chains", "-DREFRACT_MACOS11", "-DkIOMainPortDefault=kIOMasterPortDefault")
IOS_CACHE = "System/Library/Caches/com.apple.dyld/dyld_shared_cache_arm64"
MAC_CACHE = "System/Library/dyld/dyld_shared_cache_arm64e"
AUTO = "Library/Refract/LaunchDaemons"             # launchd 开机只从这里取服务（system/macos11/rootfs/fixups.py）；别处的由 rootfs.startup 按次序载入


def move_library(ctx, library, binary, work, replace=None, **options):
    """从 iPadOS 14.8（与内核同版）的缓存搬一个库到 binary；replace：另外改的依赖路径。"""
    from patches.lib.userland.dsc_derive.toolchain import setup
    setup()
    from patches.lib.userland.dsc_derive import derive
    from patches.lib.userland.dsc_derive.cache import CacheIndex
    ios, mac = Path(ctx.mount_rootfs("j96")), Path(userland.build(ctx))
    with CacheIndex(ios / IOS_CACHE) as source, CacheIndex(mac / MAC_CACHE) as target:
        real = set(target.images)
        mapping = {load["path"]: ios_binary.mac_path(load["path"], real, {library}) for load in source.images[library].loads}
        for dep, path in mapping.items():
            if dep != library:
                target.images.setdefault(dep, target.images[path])
        entry = derive.build_one(library, derive.extract(source, library, work / "extracted"), work / "libraries", work, source, target,
                                 derive.Resolver(source), nearest_export=True, **options)
    binary.parent.mkdir(parents=True, exist_ok=True)
    binary.write_bytes((work / "libraries" / library.lstrip("/")).read_bytes())
    moved = {path: path for path in entry["runtime"].get("moved_to", ())}
    ios_binary.retarget(binary, {**moved, **mapping, library: library, **(replace or {})}, minimum=MACOS_MIN)
    binary.chmod(0o755)
