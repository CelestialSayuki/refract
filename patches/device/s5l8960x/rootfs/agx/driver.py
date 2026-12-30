"""A7 GPU 用户态：12.5.8 的 AGXMetalA7 及其着色器编译器，抽成独立库放进新系统。下面以 13.7 为例，各系统不一样的地方在 <系统>/rootfs/agx（Release）。

13.7 的系统只带 AGXMetalA8/A8X；内核的 AGXAcceleratorG3 声明 MetalPluginName = AGXMetalA7，装不上就没有 Metal 设备，
CoreImage 取设备得到空指针，SpringBoard / iconservicesagent 画图标时崩溃。
13.7 的 AGXCompilerCore 也删掉了 g3-b0 目标，所以编译器核心连同它链接的 libLLVM（3902.18）一起带来：
  AGXMetalA7       → 原路径（bundle 资源 metal_rt.bc、ds.A7 原样复制）
  AGXCompilerCore  → AGXCompilerCo12.framework（插件路径由驱动指定；bundle id 不变，它按 id 找自己的 .ds 资源）
  libLLVM          → /usr/lib/libLL12.dylib
编译器插件接口只有 MTLCompilerCreate/Delete/BuildRequest/ReleaseReply 几个 C 函数。新旧路径等长，直接改字符串。
13.7 的 MTLCompiler 拿驱动给的插件路径和写死的 AGXCompilerCore 做 strcmp，不等就报 Compiler failed to build request，
所以共享缓存里它那一条路径也改成新名字。
编译管线时 13 的 MTLCompiler 把自己 libLLVM 的 Module 指针直接交给插件，两代 LLVM 的内部布局不同，会写坏 13 的 LLVMContext。
所以 AGXCompilerCo12 是一层转接（agx_compiler_shim.c，经 bitcode 换成 12 的 Module），12 的核心本体叫 AGXCompilerReal。
MTLCompilerService 里同时有 13 的 libLLVM：两份 LLVM 的 C++ 弱符号不能让 dyld 合并，编译器两件去掉弱绑定（每个槽都已有自己的定义）。
"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
from typing import NamedTuple

from core import log
from patches.device.s5l8960x.rootfs.agx import opengl
from patches.lib.epitaxy import isa
from patches.lib.userland.dyld_cache import CACHE

DRIVER = "System/Library/Extensions/AGXMetalA7.bundle"
CORE = "System/Library/PrivateFrameworks/AGXCompilerCore.framework"
CORE12 = "System/Library/PrivateFrameworks/AGXCompilerCo12.framework"
LLVM, LLVM12 = "usr/lib/libLLVM.dylib", "usr/lib/libLL12.dylib"
RENAMES = ((f"/{CORE}/AGXCompilerCore".encode(), f"/{CORE12}/AGXCompilerCo12".encode()),
           (f"/{LLVM}".encode(), f"/{LLVM12}".encode()), *opengl.RENAMES)
SHIM, REAL = f"{CORE12}/AGXCompilerCo12", f"{CORE12}/AGXCompilerReal"
SHIM_SOURCE = Path(__file__).with_name("agx_compiler_shim.c")
# 12 库在缓存里的路径 → (产物路径, 编译器/LLVM 两条改名至少出现几次, 是否去掉弱绑定)
LIBRARIES = {
    f"/{DRIVER}/AGXMetalA7": (f"{DRIVER}/AGXMetalA7", (1, 0), False),
    f"/{CORE}/AGXCompilerCore": (REAL, (1, 1), True),
    f"/{LLVM}": (LLVM12, (0, 1), True),
    **{f"/{old}": (new, (0, 0), True) for old, new in opengl.LIBRARIES.items()},
}
DIRECTORIES = (DRIVER, CORE12, *opengl.DIRECTORIES)
FILES = (LLVM12, *opengl.FILES)
COMPILER = "/System/Library/PrivateFrameworks/MTLCompiler.framework/MTLCompiler"
# CoreAnimation 的预编译管线库（default.pipelinelib）只有 A8–A13，A7 没有；它却固定 setDisableRunTimeCompilation:YES，库里查不到就
# abort（Failed to find reflection in pipeline library，backboardd 崩）。改成 NO，查不到时现场编译。
QUARTZCORE = "/System/Library/Frameworks/QuartzCore.framework/QuartzCore"
SHADER_CACHE = "/System/Library/Frameworks/OpenGLES.framework/libCoreFSCache.dylib"


class Release(NamedTuple):
    """这套东西装进哪代系统，各代不同的地方。"""
    driver_edits: tuple
    runtime_compilation: int | None             # QuartzCore 里 setDisableRunTimeCompilation: 的参数（mov w2, #1）的偏移；17 不再调用它
    cache_edits: tuple                          # 共享缓存里的其余改动
    compiler_path: bool = True                  # MTLCompiler 是否写死了插件路径
    flags: tuple = ()                           # 两个转接库的编译参数
    adapt: object = None                        # 驱动的其余改动：adapt(data)
    sources: tuple = ()                         # adapt 用到的文件，内容变了要重做
    system: object = None                       # system(ctx) → 目标系统缓存所在的根目录；默认 J96 的系统卷
    located: object = None                      # located(cache) → 位置要在缓存里现找的改动
    finish: object = None                       # finish(产物根目录)：全部做好之后再加的东西
    extra: tuple = ()                           # finish 加的程序


def no_idle_surface(address):
    """QuartzCore 按芯片号决定屏幕静止时送不送空闲画面。12 的“不缩放就不送”名单里有 A7，13、14 删了，A7 被当成支持的新芯片：
    驱动一直丢弃并打 `idle surface not dropped`。把名单（address）里的 T7000 换成 A7。15 起名单外的先问驱动，A7 答不支持，不用改。"""
    return address, struct.pack("<2Q", 0x7000, 0x7001), struct.pack("<2Q", 0x8960, 0x7001)


def ask_before_half_turn(address, *flag):
    """QuartzCore AppleCLCDDisplay::display_supports_rotation_p：12、13 问屏幕支不支持，14 起只在转 90°（第 2 位）时问，其余一律答支持。
    A7 的图层只能上下翻转（H6ADBE0 的 verify_swap_hal 只收 0 和 4，QuartzCore 送的是值 × 2），转 180°（3）送 6、左右翻转（1）送 2，
    整帧被拒（verify_swap failed）；画面的 IOFence 等不到，显卡每次卡满 5 秒后复位。改成这两种也问，不转（0）和上下翻转（2）照旧。
    flag：中间读屏幕那一位到 w9 的指令，不动。"""
    before = 0x721e02bf, 0x1a9f17e8, *flag, 0x2a080120      # tst w21, #4；cset w8, eq；…；orr w0, w9, w8
    after = 0x720002bf, 0x7a440aa2, *flag, 0x1a9f2520       # tst w21, #1；ccmp w21, #4, #2, eq；…；csinc w0, w9, wzr, hs
    return address, struct.pack(f"<{len(before)}I", *before), struct.pack(f"<{len(after)}I", *after)


def _adapt_driver(data, edits):
    for offset, old, new in edits:
        if struct.unpack_from("<I", data, offset)[0] != old:
            log.die(f"AGXMetalA7+{offset:#x} 不是 12.5.8 的原指令")
        struct.pack_into("<I", data, offset, new)


# 着色器参数的属性 → 内置函数，12 的编译器核心里有一张表。threads_per_simdgroup 指向的函数它自己没实现，编译到就 abort
# （16 的 mediaserverd 用到）；含义相同的 thread_execution_width 有实现，把这一项指过去：mov w9, #30；dup v0.2d, x9；adr x9, 函数名
THREADS_PER_SIMDGROUP = (0x15bac, (0x4e080ea0, 0xf0000509, 0x91001529), (0x528003c9, 0x4e080d20, 0x105116c9))


def _adapt_compiler(data):
    offset, old, new = THREADS_PER_SIMDGROUP
    if struct.unpack_from("<3I", data, offset) != old:
        log.die(f"AGXCompilerCore+{offset:#x} 不是 12.5.8 的原指令")
    struct.pack_into("<3I", data, offset, *new)


def _drop_weak(data):
    from runtime_libraries import commands
    dyld = next(p for k, p, _ in commands(data) if k == 0x80000022)
    struct.pack_into("<II", data, dyld + 24, 0, 0)
    flags = struct.unpack_from("<I", data, 24)[0]
    struct.pack_into("<I", data, 24, flags & ~0x18000)          # MH_WEAK_DEFINES | MH_BINDS_TO_WEAK


def _stamp(source, target, release):
    from patches.lib.userland.dsc_derive import derive
    digest = hashlib.sha256(Path(__file__).read_bytes())
    for path in (SHIM_SOURCE, opengl.SHIM_SOURCE, opengl.ACCELERATOR_SOURCE, Path(opengl.__file__), *release.sources):
        digest.update(path.read_bytes())
    root = Path(derive.__file__).parent
    for path in sorted(root.rglob("*.py")):
        digest.update(path.read_bytes())
    for cache in (source, target):
        with open(cache, "rb") as stream:
            digest.update(stream.read(104))                      # 缓存头含 UUID
    return digest.hexdigest()


def build(ctx, release):
    """返回产物根目录，里面按系统卷的相对路径摆好。输入没变就直接用上次的。"""
    from patches.lib.userland.dsc_derive.toolchain import setup
    setup()
    from patches.lib.userland.dsc_derive import derive
    from patches.lib.userland.dsc_derive.cache import CacheIndex

    native = Path(ctx.mount_rootfs(ctx.native))
    system = release.system(ctx) if release.system else Path(ctx.mount_rootfs("j96"))
    work, out = Path(ctx.wk("agx")), Path(ctx.wk("agx")) / "root"
    stamp = _stamp(native / CACHE, system / CACHE, release)
    receipt = work / "build.json"
    if receipt.is_file() and json.loads(receipt.read_text()) == {"inputs": stamp}:
        return out
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    ignore = shutil.ignore_patterns("_CodeSignature", "PlugIns")
    shutil.copytree(native / DRIVER, out / DRIVER, ignore=ignore)
    shutil.copytree(native / CORE, out / CORE12, ignore=ignore)
    import plistlib
    info_path = out / CORE12 / "Info.plist"
    info = plistlib.loads(info_path.read_bytes())
    info["CFBundleExecutable"] = "AGXCompilerCo12"
    info_path.write_bytes(plistlib.dumps(info))

    with CacheIndex(native / CACHE) as source, CacheIndex(system / CACHE) as target:
        for library, (dest, renames, private) in LIBRARIES.items():
            stage = work / "stage" / Path(library).name
            extracted = derive.extract(source, library, stage / "extracted")
            plain = opengl.DATA_SECTIONS.get(library.lstrip("/"))
            skip = [key for key in source.images[library].sections if key[0] == plain]
            entry = derive.build_one(library, extracted, stage / "out", stage, source, target, derive.Resolver(source),
                                     skip_sections=skip)
            if entry["branches_skipped"] or entry["foreign_pages_skipped"]:
                log.die(f"{library}: 还有没修的镜像外引用 {str(entry['branches_skipped'])[:300]}")
            data = bytearray((stage / "out" / library.lstrip("/")).read_bytes())
            if private:
                _drop_weak(data)
            if library == f"/{DRIVER}/AGXMetalA7":
                _adapt_driver(data, release.driver_edits)
                if release.adapt:
                    release.adapt(data)
            if dest == REAL:
                _adapt_compiler(data)
            for (old, new), least in zip(RENAMES, renames + (0,) * len(RENAMES)):
                if len(old) != len(new) or data.count(old) < least:
                    log.die(f"{library}: 找不到要改的路径 {old.decode()}")
                data = data.replace(old, new)
            if library.lstrip("/") in opengl.LIBRARIES:
                data = data.replace(f"/{opengl.ACCELERATOR}\0".encode(), f"/{opengl.ACCELERATOR_SHIM}\0".encode())
            if dest == REAL:
                data = data.replace(f"/{SHIM}".encode(), f"/{REAL}".encode())
            path = out / dest
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            derive.sign(path)
            path.chmod(0o755)
    opengl.shim(out / SHIM, SHIM_SOURCE, out / REAL, *release.flags)
    opengl.build(native, out, system / CACHE, RENAMES[0], release.flags)
    if release.finish:
        release.finish(out)
    shutil.rmtree(work / "stage")
    receipt.write_text(json.dumps({"inputs": stamp}))
    return out


def products(root, release):
    """产物里的全部程序，按这个次序签：release.extra 放在驱动包里，签驱动时会把它的哈希封进去，要先签。"""
    return [*{os.fspath(root / dest): None for dest in (*release.extra, *(d for d, _, _ in LIBRARIES.values()), SHIM)} | dict.fromkeys(opengl.machos(root))]


def machos(ctx, release):
    return products(build(ctx, release), release)


def keep_shaders(cache):
    """着色器缓存（libCoreFSCache）重启后继续用。

    苹果的缓存文件头里记着本次开机的编号，换一次开机就整份作废；原机有预编译的管线库，重编的不多。A7 没有预编译的，
    每次开机都要重编上百条管线，占满一个核近一分钟。16 起苹果自己也只对 com.apple.* 的程序这么做。
    这里只去掉开机编号的比较，编译环境（版本键）的比较留着。"""
    image = cache.images[SHADER_CACHE]
    strings, text = (image.sections[("__TEXT", name)] for name in ("__cstring", "__text"))
    name = strings["vm"] + cache.read(strings["vm"], strings["size"]).index(b"FS_CACHE_REUSE_ON_REBOOT\0")
    code = struct.unpack(f"<{text['size'] // 4}I", cache.read(text["vm"], text["size"]))
    found = []
    for index in range(len(code) - 82):
        address = text["vm"] + 4 * index
        if code[index] & 0x9f00001f == 0x90000000 and code[index] == isa.adrp(address, name, 0) \
                and code[index + 1] == 0x91000000 | (name & 0xfff) << 10:
            # memcmp(编号, 文件里的, 0x40) 后的分支：不等就作废（cbnz → nop），或者相等才用（cbz → b）
            for at in range(index, index + 80):
                old = code[at + 2]
                if code[at] == 0x52800802 and code[at + 1] >> 26 == 0x25 and old & 0xfe00001f == 0x34000000:
                    offset = (old >> 5 & 0x7ffff) - (old >> 5 & 0x40000) * 2
                    keep = 0xd503201f if old >> 24 & 1 else 0x14000000 | offset & 0x3ffffff
                    found.append((text["vm"] + 4 * (at + 2), struct.pack("<I", old), struct.pack("<I", keep)))
    if len(found) != 1:
        log.die("libCoreFSCache 里比较开机编号的地方不是恰好一处")
    return found


def cache_edits(cache, release):
    """MTLCompiler 认的插件路径改成 AGXCompilerCo12；CoreAnimation 允许现场编译管线；着色器缓存跨重启保留；OpenGL 前端接 12 的后端。"""
    old, new = RENAMES[0]
    edits = [*keep_shaders(cache), *opengl.cache_edits(cache), *release.cache_edits, *(release.located(cache) if release.located else ())]
    if release.compiler_path:
        section = cache.images[COMPILER].sections[("__TEXT", "__cstring")]
        strings = cache.read(section["vm"], section["size"])
        if strings.count(old + b"\0") != 1:
            log.die("MTLCompiler 里的插件路径不是恰好一处")
        edits.append((section["vm"] + strings.index(old + b"\0"), old, new))
    if release.runtime_compilation:
        switch = cache.images[QUARTZCORE].address + release.runtime_compilation
        edits.append((switch, struct.pack("<I", 0x52800022), struct.pack("<I", 0x52800002)))
    return edits
