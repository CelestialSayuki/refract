"""iPadOS 15.8.8 的 AGXMetalA8X（A8X 的 Metal 驱动）里要改的位置（用法见 patches/system/macos12/rootfs/ipados.py）。

25 处选择子全是立即数，调用点：AsyncScalar 1、Scalar 1、Struct 23。

偏移是驱动主程序的文件偏移（从缓存抽出来之后，文本段 vmaddr==fileoff，= DSC VA - 0x1dadb1000）。构建时逐条核对原指令。
"""
SELECTORS = {
    0x4b7b8: 0x10,                                  # IOConnectCallAsyncScalarMethod
    0x4c0ec: 0x8, 0x5fc78: 0xa,                     # Struct
    0x7a99c: 0x100,                                 # IOConnectCallScalarMethod
    **{a: 0xf for a in (0x4df40, 0x4df68, 0x4df98, 0x4dfc0, 0x4dfec, 0x4e070, 0x4e098, 0x51c90, 0x52254,
                        0x5249c, 0x53018, 0x53394, 0x53598, 0x535bc, 0x535ec, 0x539c0, 0x53b6c, 0x53bc0,
                        0x53be8, 0x53c10, 0x53e74)},  # Struct
}
FEATURE_PROFILE_AT = 0x4cea8                       # -[AGXA8XDevice featureProfile]：mov w0, #1
