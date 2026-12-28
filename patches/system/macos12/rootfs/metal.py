"""Metal 配 iOS 驱动/编译器的两处适配。

选 MTLCompiler 版本：-[_MTLDevice llvmVersion] 基类返回 3802，macOS 的 AGX 驱动都覆盖成 31001。
iOS 驱动（AGXMetalA8X 等）不覆盖（iOS 的 MTLCompiler 不分版本），拿到 3802 → MTLCompilerService 加载
MTLCompiler 3802，但 iOS 编译器插件（AGXCompilerCore-S2A8）链接的是 libLLVM 31001.255，ABI 不同，
MTLCompilerBuildRequestWithOptions 崩溃，WindowServer 编译着色器失败断言。
arm64 上 3802 只有基类会返回（真机驱动全覆盖），改基类为 31001。

metallib 平台检查：编译器产出的 metallib 头 +4 的 int16 最高位表示 macOS，iOS 编译器
（MetalLibObjectWriter::writeHeader）按模块 triple 写，函数拼接（CoreImage 运行时内核）出来的是 iOS（0x0001），
Metal 解析器在严格模式下拒收："This library format is not supported on this platform"，CoreImage 渲染全黑。
去掉 macOS 位检查（后面照常按 &0x7fff 校版本），已在机上置位验证渲染正确。
"""
from patches.lib.userland.dyld_cache import patch_words

SITES = (
    # Metal：-[_MTLDevice llvmVersion]：mov w0, #0xeda → mov w0, #0x7919
    (0x188CB3820, 0x5281DB40, 0x528F2320),
    # Metal：metallib 头解析：tbnz w8, #31, 0x188C57908 → b 0x188C57908
    (0x188C57858, 0x37F80588, 0x1400002C),
)


def apply(paths):
    return patch_words(paths, SITES)
