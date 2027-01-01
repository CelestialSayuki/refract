"""A8X 的 GPU 用户态驱动：iPadOS 15.8.8 的 AGXMetalA8X → 能在 16、17 里加载的独立 dylib（系统镜像只带 A9、A10 的驱动）。

内核 GPU 驱动 AGXG4G 同样取自 15.8.8，设备专用的命令号和参数两边天然一致；苹果自己的 A8 驱动从 15.8.8 到
tvOS 16.6，直发内核的命令号（0x8/0xa/0xf/0x10/0x100）和参数大小也没有变。A8X 的编译器 AGXCompilerCore-S2A8
在 16.7.16 缓存里还在（g4g 目标没删）。

Metal 261 → 306 的私有结构里，驱动内联读到且挪了位置的只有 render pass：0x29 插进 skipEmptyTilesOnClearEnabled，
ditherEnabled 0x29→0x2a、openGLModeEnabled 0x2a→0x2b（AGXMetalA8 16.6 读的就是新位置）。

着色器编译整套用 16.7.16 自己的（Metal、MTLCompiler、AGXCompilerCore-S2A8），请求头不用改；驱动只写交给插件的状态块。
插件认的格式没变：解析、打印状态块的函数与 15.8.8 的只差寄存器排布，A8 驱动 15.8.8 与 16.6 的状态结构也逐字段相同
（A9 那条分支 16 改了格式，不能拿来对照）。协议上只缺一个方法，由 agx_compat.c 补。

17 的 render pass 偏移和 16 一样；另在纹理描述符的 resolvedUsage 前插了 8 字节，驱动直接读的 storageMode 从 0xb8 挪到 0xc0。
驱动直接读的描述符私有结构（descriptorPrivate 的全部调用点）里只有这两类挪了位置。
"""
from pathlib import Path
import shutil
import subprocess

from core.iosbuild import build_macho, classic_fixups
from core.patch import Patch
from patches.lib.userland import macho_patch
from patches.system.ios16.rootfs import derive
from patches.system.ios16.rootfs.agx import _nonuniform
from patches.system.ios16.rootfs.common import native, record, recorded, source, system

BUNDLE = "System/Library/Extensions/AGXMetalA8X.bundle"
GL_BUNDLE = "System/Library/Extensions/AGXGLDriver.bundle"
LIBRARY = f"/{BUNDLE}/AGXMetalA8X"
COMPAT = f"{BUNDLE}/refract-agx.dylib"

# 文件偏移（= 缓存地址 - 0x1dadb1000），原指令，新指令
RENDER_PASS = (
    (0x3b704, 0x3940ab68, 0x3940af68),      # ldrb w8,  [x27, #0x2a → #0x2b]  openGLModeEnabled
    (0x3b7e8, 0x3940a76b, 0x3940ab6b),      # ldrb w11, [x27, #0x29 → #0x2a]  ditherEnabled
    (0x3b880, 0x3940a76c, 0x3940ab6c),      # ldrb w12, [x27, #0x29 → #0x2a]
    (0x6d784, 0x3940a808, 0x3940ac08),      # ldrb w8,  [x0,  #0x2a → #0x2b]
)
# 不支持非均匀线程组，同 AGXMetalA8（(抛异常的 dispatchThreads, 同类 dispatchThreadgroups)）
NONUNIFORM = ((0x9970, 0x9818), (0xc318, 0xc184))
CAVE = 0x1200                                # __text 从 0x1370 起，头到 0x1000


def _sign(path):
    subprocess.run(["codesign", "--remove-signature", str(path)], check=True, capture_output=True)      # 不沿用原来的标识和授权
    macho_patch.sign(path, *macho_patch.PAGE_4K, *macho_patch.SHA256)
    return macho_patch.cdhash(path)


def build(source_root, src, edits):
    work = src.out / "agx"
    (binary, entry), = derive.libraries(source_root, src, (LIBRARY,), work)
    bundles = work / "bundle"
    for bundle in (BUNDLE, GL_BUNDLE):
        shutil.copytree(source_root / bundle, bundles / bundle, ignore=shutil.ignore_patterns("_CodeSignature"))
    driver = bundles / LIBRARY.lstrip("/")
    driver.write_bytes(macho_patch.edit(binary.read_bytes(), edits, "AGXMetalA8X"))
    nonuniform = _nonuniform(driver, NONUNIFORM, work=work, cave=CAVE)
    data = bytearray(driver.read_bytes())
    macho_patch.add_library(data, COMPAT)
    driver.write_bytes(data)
    build_macho(Path(__file__).with_name("agx_compat.c"), bundles / COMPAT, "16.0", "-Os", dylib=f"/{COMPAT}",
                cflags=("-Wall", "-Werror", "-lobjc", *classic_fixups(), "-Wl,-no_warn_inits"))
    hashes = [_sign(path) for path in (bundles / COMPAT, driver, bundles / GL_BUNDLE / "AGXGLDriver")]
    record(src, "agx", hashes)
    return dict(cdhashes=hashes, bindings=entry["binding_records"], nonuniform=nonuniform)


class Agx(Patch):
    layer = "rootfs"
    role = "overlay"
    requires = ("rootfs.base_stream",)
    note = "15.8.8 的 AGXMetalA8X、AGXGLDriver"
    edits = RENDER_PASS         # 驱动里要改的指令
    gpu_compat = None           # 各系统填：system/<系统>/rootfs/gpu_compat.py

    def signing_inputs(self, ctx):
        return recorded(ctx, "agx")

    def cache_edits(self, ctx, cache):
        return self.gpu_compat.cache_edits(cache)

    def apply(self, ctx, art=None):
        src = source(ctx)
        ctx.patch_reports[self.id] = build(native(ctx), src, self.edits)
        ctx.ssh.deploy_path(str(src.out / "agx/bundle"), system(ctx), uid=0, gid=0)
