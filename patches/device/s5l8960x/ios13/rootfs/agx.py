"""A7 GPU 用户态：12.5.8 的 AGXMetalA7 及其着色器编译器，抽成独立库放进 13.7。

13.7 的系统只带 AGXMetalA8/A8X；内核的 AGXAcceleratorG3 声明 MetalPluginName = AGXMetalA7，装不上就没有 Metal 设备，
CoreImage 取设备得到空指针，SpringBoard / iconservicesagent 画图标时崩溃。
13.7 的 AGXCompilerCore 也删掉了 g3-b0 目标，所以编译器核心连同它链接的 libLLVM（3902.18）一起带来：
  AGXMetalA7       → 原路径（bundle 资源 metal_rt.bc、ds.A7 原样复制）
  AGXCompilerCore  → AGXCompilerCo12.framework（插件路径由驱动指定；bundle id 不变，它按 id 找自己的 .ds 资源）
  libLLVM          → /usr/lib/libLL12.dylib
编译器插件接口只有 MTLCompilerCreate/Delete/BuildRequest/ReleaseReply 几个 C 函数。新旧路径等长，直接改字符串。
13.7 的 MTLCompiler 拿驱动给的插件路径和写死的 AGXCompilerCore 做 strcmp，不等就报 Compiler failed to build request，
所以共享缓存里它那一条路径也改成新名字（页哈希一并更新，新的缓存 cdhash 进 TrustCache）。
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
import subprocess
from typing import NamedTuple

from core import log
from core.patch import Patch
from patches.device.s5l8960x.ios13.impl.rootfs import opengl
from patches.lib.epitaxy import isa
from patches.lib.userland import macho_patch
from patches.lib.userland.dyld_cache import apply_edits

CACHE = "System/Library/Caches/com.apple.dyld/dyld_shared_cache_arm64"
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

# 驱动里内联读写的框架结构，13 改了布局的地方：(文件偏移, 12 的原指令, 新指令)。对照 13.7 的 AGXMetalA8 与 Metal 类型信息。
SWIZZLE = 0xab000                                               # __TEXT 末尾的空白，放 13 的默认 swizzle
DRIVER_EDITS = (
    # IOAccelResource：13 在 +0x40 插了一个字段，共享区指针移到 +0x48
    (0x03ba4, 0xf9402109, 0xf9402509),   # ldr x9, [x8, #0x40] → [x8, #0x48]
    # MTLTextureDescriptorPrivate：storageMode 0x90 → 0xa0，swizzle 0x58 的 Q → 0x54 的 I
    (0x589b4, 0xf9404b25, 0xf9405325),   # ldr x5, [x25, #0x90] → [x25, #0xa0]
    (0x589c8, 0xf9402f2a, 0xb940572a),   # ldr x10, [x25, #0x58] → ldr w10, [x25, #0x54]
    (0x7ec8c, 0xf9404ac5, 0xf94052c5),   # ldr x5, [x22, #0x90] → [x22, #0xa0]
    (0x7ec90, 0xa9459ac8, 0xb94056c8),   # ldp x8, x6, [x22, #0x58] → ldr w8, [x22, #0x54]
    (0x7eca8, 0xf94012cc, 0xa94236cc),   # ldr x12, [x22, #0x20] → ldp x12, x13, [x22, #0x20]
    (0x7ecac, 0xb9402acd, 0xf94032c6),   # ldr w13, [x22, #0x28] → ldr x6, [x22, #0x60]
    # swizzle 编码：12 每通道半字节（R G B A 0 1），13 每通道一字节（0 1 R G B A）。硬件码 4 = 0、5 = 1
    (0x58634, 0x5304192b, 0x5308292b),   # ubfx w11, w9, #4, #3 → #8
    (0x5863c, 0x5308292d, 0x5310492d),   # ubfx w13, w9, #8, #3 → #16
    (0x58640, 0x530c3929, 0x53186929),   # ubfx w9, w9, #12, #3 → #24
    (0x58644, 0x5298000e, 0x5280058e),   # mov w14, #0xc000 → #0x2c
    (0x58648, 0x72a0004e, 0xd503201f),   # movk w14, #2, lsl #16 → nop
    (0x5864c, 0x2a0e014a, 0x2a0a19ca),   # orr w10, w10, w14 → orr w10, w14, w10, lsl #6
    # 驱动自建纹理的默认 swizzle：mov #0x3210 → ldr wN, SWIZZLE
    (0x0bab0, 0x52864208, 0x184faa88), (0x0c2a8, 0x52864209, 0x184f6ac9), (0x0c864, 0x52864208, 0x184f3ce8),
    (0x0c8cc, 0x52864208, 0x184f39a8), (0x0cdc8, 0x52864209, 0x184f11c9), (0x18f98, 0xd286420a, 0x1849034a),
    (0x7f1c0, 0x52864209, 0x1815f209), (0x837c0, 0xd2864209, 0x1813c209), (0x84810, 0x52864209, 0x18133f89),
    (0x84e84, 0x52864208, 0x18130be8),
    (SWIZZLE, 0, 0x05040302),
)


class Release(NamedTuple):
    """这套东西装进哪代系统，各代不同的地方。"""
    driver_edits: tuple
    runtime_compilation: int                    # QuartzCore 里 setDisableRunTimeCompilation: 的参数（mov w2, #1）的偏移
    cache_edits: object                         # 共享缓存里的其余改动：cache_edits(ctx, cache)
    compiler_path: bool = True                  # MTLCompiler 是否写死了插件路径
    flags: tuple = ()                           # 两个转接库的编译参数
    adapt: object = None                        # 驱动的其余改动：adapt(data)
    sources: tuple = ()                         # adapt 用到的文件，内容变了要重做
    system: object = None                       # system(ctx) → 目标系统缓存所在的根目录；默认 J96 的系统卷


def no_idle_surface(address):
    """QuartzCore 按芯片号决定屏幕静止时送不送空闲画面。12 的“不缩放就不送”名单里有 A7，13、14 删了，A7 被当成支持的新芯片：
    驱动一直丢弃并打 `idle surface not dropped`。把名单（address）里的 T7000 换成 A7。15 起名单外的先问驱动，A7 答不支持，不用改。"""
    return address, struct.pack("<2Q", 0x7000, 0x7001), struct.pack("<2Q", 0x8960, 0x7001)


def _cache_edits(ctx, cache):
    """不送空闲画面；摄像头放开多路输出；baseband 开着时改基带硬件配置。"""
    from patches.device.s5l8960x.ios13.impl.rootfs import baseband_product
    from patches.device.s5l8960x.ios13.rootfs import camera_config
    baseband = "baseband" in ctx.t.get("features", ())
    return [no_idle_surface(0x18705a108), *camera_config.cache_edits(cache)] + (baseband_product.cache_edits(cache) if baseband else [])


IOS13 = Release(DRIVER_EDITS, 0x10f568, _cache_edits)


def _adapt_driver(data, edits):
    for offset, old, new in edits:
        if struct.unpack_from("<I", data, offset)[0] != old:
            log.die(f"AGXMetalA7+{offset:#x} 不是 12.5.8 的原指令")
        struct.pack_into("<I", data, offset, new)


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


def _build_shim(root, flags):
    path = root / SHIM
    subprocess.run(["xcrun", "--sdk", "iphoneos", "clang", "-arch", "arm64", "-miphoneos-version-min=13.0", "-Os", "-Wall",
                    "-fvisibility=hidden", "-dynamiclib", "-compatibility_version", "1.0", "-current_version", "1.0", "-Wl,-no_fixup_chains", "-Wl,-no_warn_inits", "-Wl,-w",
                    "-install_name", f"/{SHIM}", f"-Wl,-reexport_library,{root / REAL}", *flags, str(SHIM_SOURCE), "-o", str(path)],
                   check=True)
    macho_patch.sign(path, *macho_patch.SHA256)


def build(ctx, release=IOS13):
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

    tool = derive.extractor(work)
    with CacheIndex(native / CACHE) as source, CacheIndex(system / CACHE) as target:
        for library, (dest, renames, private) in LIBRARIES.items():
            stage = work / "stage" / Path(library).name
            extracted = derive.extract(native / CACHE, tool, library, stage / "extracted")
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
    _build_shim(out, release.flags)
    opengl.build(native, out, system / CACHE, RENAMES[0], release.flags)
    shutil.rmtree(work / "stage")
    receipt.write_text(json.dumps({"inputs": stamp}))
    return out


def machos(ctx, release=IOS13):
    root = build(ctx, release)
    return [*{os.fspath(root / dest): None for dest in (*(d for d, _, _ in LIBRARIES.values()), SHIM)} | dict.fromkeys(opengl.machos(root))]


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


def cache_plan(ctx, release=IOS13):
    """共享缓存的改动：MTLCompiler 认的插件路径改成 AGXCompilerCo12；CoreAnimation 允许现场编译管线；着色器缓存跨重启保留；OpenGL 前端接 12 的后端；
    其余功能的改动由 release.cache_edits 给出（页哈希要一次算完，所以都并在这里）。"""
    from patches.lib.userland.dsc_derive.toolchain import setup
    setup()
    from patches.lib.userland.dsc_derive.cache import CacheIndex
    from patches.lib.userland.dyld_cache import plan_edits
    system, (old, new) = Path(ctx.mount_rootfs("j96")), RENAMES[0]
    edits = []
    with CacheIndex(system / CACHE) as cache:
        if release.compiler_path:
            section = cache.images[COMPILER].sections[("__TEXT", "__cstring")]
            strings = cache.read(section["vm"], section["size"])
            if strings.count(old + b"\0") != 1:
                log.die("MTLCompiler 里的插件路径不是恰好一处")
            edits.append((section["vm"] + strings.index(old + b"\0"), old, new))
        switch = cache.images[QUARTZCORE].address + release.runtime_compilation
        edits += [(switch, struct.pack("<I", 0x52800022), struct.pack("<I", 0x52800002)),
                  *keep_shaders(cache), *opengl.cache_edits(cache), *release.cache_edits(ctx, cache)]
    return plan_edits(system, edits, owner="rootfs.agx")


class Agx(Patch):
    id = "rootfs.agx"
    layer = "rootfs"
    role = "overlay"
    requires = ("rootfs.base_stream",)
    note = "12.5.8 的 A7 Metal / OpenGL 驱动与着色器编译器放进 13.7"
    release = IOS13

    def apply(self, ctx, art=None):
        root, ssh, mount = build(ctx, self.release), ctx.ssh, "/mnt6"
        ssh.mount(ctx.t["mounts"]["system_b"], mount)
        for directory in DIRECTORIES:
            ssh.deploy_path(str(root / directory), f"{mount}/{directory}", uid=0, gid=0)
            ssh.sh(f'/usr/sbin/chown -R 0:0 "{mount}/{directory}" && chmod 755 "{mount}/{directory}"')
        for name in FILES:
            dest = f"{mount}/{name}"
            ssh.deploy_path(str(root / name), dest)
            ssh.sh(f'/usr/sbin/chown 0:0 "{dest}" && chmod 755 "{dest}"')
        apply_edits(ssh, mount, cache_plan(ctx, self.release))
        ssh.sync()
