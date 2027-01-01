"""A8X 的视频解码器，取自 J81 自己的 15.8.8。

解码器 H264H6 / MP4VH6 对应内核 AppleVXD393（iPad 5 的是 H8）。相机插件 H6ISP、H.264 编码器 H264H7、JPEGH1 16 的缓存里自带；
SIS 与 GyroVideoStabilization 不搬：前者要光学防抖，后者 16 的 CMCapture 不再加载，两者都缺 CMCapture 导出。
"""
from patches.system.ios16.rootfs import media


class Media(media.Media):
    id = "rootfs.media"
    note = "15.8.8 的 H264H6、MP4VH6 解码器"
    libraries = (
        "/System/Library/VideoDecoders/H264H6.videodecoder",
        "/System/Library/VideoDecoders/MP4VH6.videodecoder",
    )
