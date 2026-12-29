"""Metal 按 llvmVersion 31001 加载的 MTLCompiler 前端改成 iPadOS 那份（ipados 放在 TOOLCHAIN_DIR）。

MTLCompiler 前端与 GPU 编译器插件共享 LLVM 对象（LLVMContext/Module 直接交给插件），两边必须是同一份 libLLVM。
macOS 的 GPUCompiler 31001 libLLVM 对 A7、A8X（g4g-a1）建出的编译器无效；iOS 的插件配 macOS 前端则对象布局不同、
内存互相踩坏。所以这些机器用 iPadOS 整套编译器（MTLCompiler + GPUCompiler 各库 + libLLVM），Metal 只换加载路径（MTLCompilerService 自己那份串在 ipados 里改）。
新路径比原串短，原地写入后补 NUL，只改落在新串（含结尾 NUL）里的字。
"""
import struct

from patches.lib.userland.dyld_cache import patch_words

TOOLCHAIN_DIR = "/System/Library/PrivateFrameworks/GPUCompiler.framework/iOS"        # ipados 层把 iPadOS 的编译器放在这里
MTLCOMPILER_31001 = (b"/System/Library/PrivateFrameworks/MTLCompiler.framework/Versions/31001/MTLCompiler\0",
                     TOOLCHAIN_DIR.encode() + b"/MTLCompiler\0")

PATH_VA = 0x188D3DE34                    # Metal __cstring："…/MTLCompiler.framework/Versions/31001/MTLCompiler"
OLD, NEW = MTLCOMPILER_31001
assert len(NEW) <= len(OLD) - len(OLD) % 4


def _sites():
    span = (len(NEW) + 3) & ~3
    new = NEW.ljust(span, b"\0")
    return tuple((PATH_VA + i, struct.unpack_from("<I", OLD, i)[0], struct.unpack_from("<I", new, i)[0])
                 for i in range(0, span, 4) if OLD[i:i + 4] != new[i:i + 4])


SITES = _sites()


def apply(paths):
    return patch_words(paths, SITES)
