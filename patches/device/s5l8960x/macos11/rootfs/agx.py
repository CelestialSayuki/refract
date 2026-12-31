"""A7 GPU 用户态放进 macOS 11.6：12.5.8 的 AGXMetalA7 与着色器编译器。

11.6 的 Metal、IOAccelerator 与 14.8 同一代，驱动沿用 ios14 的改法（结构布局、资源参数），macOS 只多三件事：
  - 平台与依赖路径改成 macOS 的（ios_binary），4K 页重签；
  - 驱动直发的选择子一律 +0x1000，内核见到就原样放行（kc.mac_graphics）；
  - agx_shim.c 作为驱动的附加依赖，补 macOS 的 Metal 要问的东西。
11.6 比 14.8 又挪了位置的只有渲染通道描述符 +0x80 之后、采样器描述符第 23 位之后；驱动读前者只到 +0x48，后者走取值方法，不用改。
编译器用 macOS 自带的 31001 前端，只有 A7 的核心和它的 libLLVM（3902.18）来自 12，中间由 agx_compiler_shim.c 经 bitcode 转接。
全部是新文件，不改共享缓存。OpenGL 不带。
"""
import plistlib
import shutil
from pathlib import Path

from core import log
from patches.device.s5l8960x.ios14.rootfs import agx as ios14
from patches.device.s5l8960x.macos11.rootfs.common import MAC_CACHE, MACOS_MIN, TARGET
from patches.device.s5l8960x.rootfs.agx import driver
from patches.lib.userland.dyld_cache import CACHE
from patches.system.macos12.rootfs import ios_binary, layer, userland

DRIVER, CORE = f"/{driver.DRIVER}/AGXMetalA7", f"/{driver.CORE}/AGXCompilerCore"
AGX_SHIM = f"/{driver.DRIVER}/refract-agx-shim.dylib"             # 驱动包内：WindowServer 沙盒可读
SHIM_SOURCE = Path(__file__).with_name("agx_shim.c")
FOLDERS = {driver.DRIVER: "AGXMetalA7", driver.CORE12: "AGXCompilerCo12"}
TOOLCHAIN = "/System/Library/PrivateFrameworks/GPUCompiler.framework/Versions/31001/Libraries"
DYLIB = (*TARGET, "-Os", "-Wall", "-fvisibility=hidden", "-dynamiclib", "-Wl,-no_warn_inits", "-Wl,-w")

MOV_W1 = 0x52800001
# 装载选择子的指令：(偏移, 原指令, 新指令)。内核只放行设备 0x9、共享 0xb/0xc，与 mac_graphics.c 一致
SELECTORS = (
    (0x14890, 0x321e07e1, MOV_W1 | 0x100c << 5),                 # orr w1, wzr, #0xc：异步通知
    (0x15168, MOV_W1 | 0x9 << 5, MOV_W1 | 0x1009 << 5),
    *((at, MOV_W1 | 0xb << 5, MOV_W1 | 0x100b << 5) for at in (
        0x16964, 0x16988, 0x169b8, 0x169e0, 0x16a08, 0x16abc, 0x16adc, 0x1c390, 0x1c7cc, 0x1caa0, 0x1d3f8, 0x1d988,
        0x1dba8, 0x1dbc8, 0x1dc00, 0x1dfc8, 0x1e1ac, 0x1e1e8, 0x1e210, 0x1e254, 0x1e4b0, 0x30604)),
)


@layer.overlay("agx", SHIM_SOURCE, driver.SHIM_SOURCE, driver.__file__, ios14.__file__, ios14.ARGS_SOURCE, ios_binary.__file__)
def build(ctx, root):
    from patches.lib.userland.dsc_derive.toolchain import setup
    setup()
    from patches.lib.userland.dsc_derive import derive
    from patches.lib.userland.dsc_derive.cache import CacheIndex

    native, mac = Path(ctx.mount_rootfs(ctx.native)), Path(userland.build(ctx))
    ignore = shutil.ignore_patterns("_CodeSignature", "PlugIns")
    shutil.copytree(native / driver.DRIVER, root / driver.DRIVER, ignore=ignore)
    shutil.copytree(native / driver.CORE, root / driver.CORE12, ignore=ignore)
    for folder, name in FOLDERS.items():
        path = root / folder / "Info.plist"
        ios_binary.retarget_plist(path)
        path.write_bytes(plistlib.dumps(plistlib.loads(path.read_bytes()) | {"CFBundleExecutable": name, "LSMinimumSystemVersion": "11.0"}))

    # 编译器两件的新路径与原路径等长，字符串直接换；RENAMES 其余几条是 OpenGL 的
    renames = driver.RENAMES[:2]
    libraries = {name: driver.LIBRARIES[name] for name in (DRIVER, CORE, f"/{driver.LLVM}")}
    own = {f"/{path}": f"/{path}" for path in (f"{driver.DRIVER}/AGXMetalA7", driver.REAL, driver.LLVM12)}
    with CacheIndex(native / CACHE) as source, CacheIndex(mac / MAC_CACHE) as target:
        real = set(target.images)
        mapping = {dep: ios_binary.mac_path(dep, real, set(libraries)) for library in libraries
                   for dep in (load["path"] for load in source.images[library].loads) if dep not in libraries}
        for dep, path in mapping.items():
            target.images.setdefault(dep, target.images[path])   # 按源路径查目标导出
        for library, (dest, least, private) in libraries.items():
            stage = root.parent / "stage" / Path(library).name
            entry = derive.build_one(library, derive.extract(source, library, stage / "extracted"),
                                     stage / "out", stage, source, target, derive.Resolver(source))
            if entry["branches_skipped"] or entry["foreign_pages_skipped"]:
                log.die(f"{library}: 还有没修的镜像外引用 {str(entry['branches_skipped'])[:300]}")
            data = bytearray((stage / "out" / library.lstrip("/")).read_bytes())
            if private:
                driver._drop_weak(data)
            if library == DRIVER:
                driver._adapt_driver(data, (*ios14.DRIVER_EDITS, *SELECTORS))
                ios14.adapt(data)
            for (old, new), count in zip(renames, least):
                if len(old) != len(new) or data.count(old) < count:
                    log.die(f"{library}: 找不到要改的路径 {old.decode()}")
                data = data.replace(old, new)
            if dest == driver.REAL:
                data = data.replace(f"/{driver.SHIM}".encode(), f"/{driver.REAL}".encode())
            path = root / dest
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            moved = {p: p for p in entry["runtime"].get("moved_to", ())}
            ios_binary.retarget(path, {**moved, **mapping, **own}, (AGX_SHIM,) if library == DRIVER else (), MACOS_MIN)
            path.chmod(0o755)
    layer.compile(SHIM_SOURCE, root / AGX_SHIM.lstrip("/"), *DYLIB, "-install_name", AGX_SHIM, "-lobjc", frameworks=("CoreFoundation",))
    layer.compile(driver.SHIM_SOURCE, root / driver.SHIM, *DYLIB, "-DIOS14", f'-DLLVM13="{TOOLCHAIN}/libLLVM.dylib"',
                  f'-DGPUCOMPILER="{TOOLCHAIN}/libGPUCompilerImpl.dylib"', "-compatibility_version", "1.0", "-current_version", "1.0",
                  "-install_name", f"/{driver.SHIM}", f"-Wl,-reexport_library,{root / driver.REAL}")
    shutil.rmtree(root.parent / "stage")
    # 里面的先签；最后封 bundle，主程序随之重签
    return [ios_binary.sign(root / name) for name in (driver.LLVM12, driver.REAL, AGX_SHIM.lstrip("/"), *FOLDERS)]


class Agx(layer.Layer):
    id = "rootfs.agx"
    note = "12.5.8 的 A7 Metal 驱动与着色器编译器放进 macOS 11.6"
    build = staticmethod(build)
