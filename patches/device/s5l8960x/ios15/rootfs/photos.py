"""照片 App 不走 ASTC 缩略图表：A7 的显卡没有 ASTC。

15 的 +[PLThumbnailManagerCore supportedThumbnailFormatIDsForDeviceConfiguration:] 见 iPad 就给 3316、3355
（Square128_ASTC、Square32_ASTC），不查 supportsASTC；15 支持的 iPad 从 A8 起，都有。照片把表里的数据直接传给显卡
（格式 204），Metal 校验不过就 abort：缩略图一小（缩小网格）照片就闪退，再开又停在同一处接着闪退。
换成不压缩的表不行：15 的 PLTableThumbnailEncoder 只会写 ASTC 和 BC7，不压缩的只剩读，缩略图会是空的。

PhotosUICore 自带开关 PXGridKitSettings.disableLowResThumbnails：打开后不再要表里的数据，每张都按普通图片取。
那条路上传前查 MTLPixelFormatGetInfoForDevice，显卡不支持的格式先重画。让取值函数固定返回 1。
缩略图表和图库不动；availableThumbnailSizes 照旧（几个布局要用），所以不去改格式列表。
"""
from core.overlay import SourceOverlay


class Photos(SourceOverlay):
    id = "rootfs.photos"
    note = "照片 App 不把 ASTC 缩略图直接传给显卡（A7 不支持，缩小网格会闪退）"

    def cache_edits(self, ctx, cache):
        # -[PXGridKitSettings disableLowResThumbnails]：ldrb w0, [x0, x8] → mov w0, #1
        return ((0x195a83ca4, bytes.fromhex("00686838"), bytes.fromhex("20008052")),)
