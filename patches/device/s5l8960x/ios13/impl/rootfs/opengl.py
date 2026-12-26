"""A7 的 OpenGL ES：12.5.8 的整套后端（引擎、共享库、驱动、着色器编译服务）成套放进 13.7。

13.7 的 AGXGLDriver 只认 A8 起的 GPU，在 A7 上提交的命令全被内核拒绝（The graphics driver has encountered internal error），
mediaserverd 预热 HDR 着色器时反复崩溃，SpringBoard 主线程同步等它 → 看门狗重启，停在苹果标。
只换驱动不行：引擎与驱动之间的纹理/共享状态结构 12 与 13 不同。前端 OpenGLES 留 13 的（焊在共享缓存里、全系统直接绑定），边界只有：
  - GL 函数派发表：457 个入口的偏移 12 与 13 全部相同；
  - 引擎路径字符串 → GLEngin2（opengl_engine_shim.c）；
  - 三个共享状态函数 → 缓存里改成经槽跳转，由 GLEngin2 的构造函数指到 12 的实现。
库改名后与 13 自带的同名库并存；libCVMSPluginSupport / libCoreVMClient 用 13 的。
IOAccelerator 也用 13 的，但经 IOAccelerato2 转一层：13 内核给新建资源的参数加了字段，12 的调用方留的是栈残留（opengl_accelerator_shim.c）。
着色器编译服务 AGXCompilerService 两代 XPC 协议相同，换 12 的并链到 AGXCompilerCo12。
"""
import os
from pathlib import Path
import plistlib
import shutil
import struct
import subprocess

from patches.lib.userland import macho_patch
from core import log
from patches.lib.epitaxy import isa

GLES = "System/Library/Frameworks/OpenGLES.framework"
GL_DRIVER = "System/Library/Extensions/AGXGLDriver.bundle"
SUPPORT = "System/Library/PrivateFrameworks/GPUSupport.framework"
CONNECTION = "System/Library/PrivateFrameworks/AGXCompilerConnection.framework"
SERVICE = f"{CONNECTION}/XPCServices/AGXCompilerService.xpc"
ENGINE_SHIM, ENGINE = f"{GLES}/GLEngine.bundle/GLEngin2", f"{GLES}/GLEngine.bundle/GLEngin3"
SHARED = f"{GLES}/libGFXShare2.dylib"
# 12 库在缓存里的路径 → 新路径（等长）；None = 不改名
LIBRARIES = {
    f"{GLES}/GLEngine.bundle/GLEngine": ENGINE,
    f"{GLES}/libGFXShared.dylib": SHARED,
    f"{GLES}/libGLImage.dylib": f"{GLES}/libGLImag2.dylib",
    f"{GLES}/libGLProgrammability.dylib": f"{GLES}/libGLProgrammabilit2.dylib",
    f"{GLES}/libGLVMPlugin.dylib": f"{GLES}/libGLVMPlugi2.dylib",
    f"{GLES}/libCoreFSCache.dylib": f"{GLES}/libCoreFSCach2.dylib",
    f"{SUPPORT}/libGPUSupportMercury.dylib": f"{SUPPORT}/libGPUSupportMercur2.dylib",
    f"{CONNECTION}/AGXCompilerConnection": f"{CONNECTION}/AGXCompilerConnectio2",
    f"{GL_DRIVER}/AGXGLDriver": f"{GL_DRIVER}/AGXGLDriver",
}
RENAMES = tuple((f"/{old}".encode(), f"/{new}".encode()) for old, new in LIBRARIES.items() if old != new)
# 内置着色器数据，不含指针；里面的数对会被当成缓存地址
DATA_SECTIONS = {f"{GLES}/libGLProgrammability.dylib": "__GLSLBUILTINS"}
SHIM_SOURCE = Path(__file__).with_name("opengl_engine_shim.c")
ACCELERATOR = "System/Library/PrivateFrameworks/IOAccelerator.framework/IOAccelerator"
ACCELERATOR_SHIM = f"{ACCELERATOR[:-1]}2"
ACCELERATOR_SOURCE = Path(__file__).with_name("opengl_accelerator_shim.c")
FILES = (*(new for new in LIBRARIES.values() if not new.startswith(GL_DRIVER)), ENGINE_SHIM, ACCELERATOR_SHIM, f"{SERVICE}/AGXCompilerService")
DIRECTORIES = (GL_DRIVER,)

FRONT = f"/{GLES}/OpenGLES"
ENGINE_NAME, NEW_ENGINE_NAME = b"/GLEngine.bundle/GLEngine\0", b"/GLEngine.bundle/GLEngin2\0"
HOOKS = (b"_gfxCreateSharedState", b"_gfxRetainSharedStateAndHash", b"_gfxReleaseSharedStateAndHash")


def _slots(cache):
    """三个转接槽借用 13 libGFXShared 的 __DATA,__common：它的引擎不再加载，这些全局没有别人用。"""
    image = cache.images[f"/{GLES}/libGFXShared.dylib"]
    section = image.sections[("__DATA", "__common")]
    if section["size"] < 24 or section["vm"] % 8:
        log.die("libGFXShared 的 __common 放不下转接槽")
    return image, section["vm"]


def cache_edits(cache):
    section = cache.images[FRONT].sections[("__TEXT", "__cstring")]
    strings = cache.read(section["vm"], section["size"])
    if strings.count(ENGINE_NAME) != 1:
        log.die("OpenGLES 里的引擎路径不是恰好一处")
    edits = [(section["vm"] + strings.index(ENGINE_NAME), ENGINE_NAME, NEW_ENGINE_NAME)]
    image, slot = _slots(cache)
    for index, name in enumerate(HOOKS):
        address, target = image.exports[name], slot + 8 * index
        code = struct.pack("<3I", isa.adrp(address, target, 16),
                           0xf9400210 | (target & 0xfff) // 8 << 10, 0xd61f0200)                     # ldr x16, [x16, #槽]; br x16
        edits.append((address, cache.read(address, 12), code))
    return edits


def _shim(path, source, reexport, *extra):
    path.parent.mkdir(parents=True, exist_ok=True)
    install = path.as_posix().split("/root/", 1)[1]
    subprocess.run(["xcrun", "--sdk", "iphoneos", "clang", "-arch", "arm64", "-miphoneos-version-min=13.0", "-Os", "-Wall",
                    "-fvisibility=hidden", "-dynamiclib", "-compatibility_version", "1.0", "-current_version", "1.0", "-Wl,-no_fixup_chains", "-Wl,-no_warn_inits", "-Wl,-w",
                    "-install_name", f"/{install}", f"-Wl,-reexport_library,{reexport}", *extra, str(source), "-o", str(path)],
                   check=True)
    macho_patch.sign(path, *macho_patch.SHA256)


def build(native, out, system, compiler, flags=()):
    """库已经由 agx.build 抽好放进 out；这里补两个转接库、编译服务、bundle 资源。"""
    from patches.lib.userland.dsc_derive.cache import CacheIndex
    ignore = shutil.ignore_patterns("_CodeSignature")
    shutil.copytree(native / GL_DRIVER, out / GL_DRIVER, ignore=ignore, dirs_exist_ok=True)
    with CacheIndex(system) as cache:
        image, slot = _slots(cache)
        distance = slot - image.exports[HOOKS[0]]
    stub = out.parent / "IOAccelerator.tbd"
    stub.write_text(f"--- !tapi-tbd\ntbd-version: 4\ntargets: [ arm64-ios ]\ninstall-name: '/{ACCELERATOR}'\n...\n")
    _shim(out / ACCELERATOR_SHIM, ACCELERATOR_SOURCE, stub, *flags)
    resident = [out / new for new in LIBRARIES.values() if not new.startswith((GL_DRIVER, ENGINE))]
    _shim(out / ENGINE_SHIM, SHIM_SOURCE, out / ENGINE, f"-DSLOT_DISTANCE={distance:#x}", *map(str, resident))

    service = out / SERVICE / "AGXCompilerService"
    service.parent.mkdir(parents=True, exist_ok=True)
    data = (native / SERVICE / "AGXCompilerService").read_bytes()
    if compiler[0] not in data:
        log.die("AGXCompilerService 里没有编译器路径")
    service.write_bytes(data.replace(*compiler))
    entitlements = out.parent / "AGXCompilerService.plist"
    entitlements.write_bytes(plistlib.dumps({"seatbelt-profiles": ["AGXCompilerService"]}))
    identifier = plistlib.loads((native / SERVICE / "Info.plist").read_bytes())["CFBundleIdentifier"]
    macho_patch.sign(service, *macho_patch.SHA256, identifier=identifier, entitlements=entitlements)


def machos(root):
    return [os.fspath(root / path) for path in (*FILES, f"{GL_DRIVER}/AGXGLDriver")]
