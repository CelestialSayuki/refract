"""iPadOS 15.8.8 的 AGXMetalA8（A8 的 Metal 驱动）里要改的位置（用法见 patches/system/macos12/rootfs/ipados.py）。

由 A8X 那份按前后 44 条指令（跳转、adrp、立即数不比）逐处对应：每处唯一，一处 43 条相同、其余全同；另外数过三个 IOConnectCall* 桩的调用点，
和 A8X 一样是 25 处（AsyncScalar 1、Scalar 1、Struct 23），没有漏的。已在 J96 上机。

偏移是驱动主程序的文件偏移（从缓存抽出来之后，文本段 vmaddr==fileoff）。构建时逐条核对原指令。
"""
SELECTORS = {
    0x83268: 0x10,                                  # IOConnectCallAsyncScalarMethod
    0x83b9c: 0x8, 0x96794: 0xa,                     # Struct
    0x80b8: 0x100,                                 # IOConnectCallScalarMethod
    **{a: 0xf for a in (0x85984, 0x859ac, 0x859dc, 0x85a04, 0x85a30, 0x85ab4, 0x85adc, 0x88d84, 0x89348,
                        0x89590, 0x8a10c, 0x8a488, 0x8a68c, 0x8a6b0, 0x8a6e0, 0x8aab4, 0x8ac60, 0x8acb4,
                        0x8acdc, 0x8ad04, 0x8af68)},  # Struct
}
FEATURE_PROFILE_AT = 0x848ec                       # -[AGXA8Device featureProfile]：mov w0, #1
