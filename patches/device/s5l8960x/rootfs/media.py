"""A7 的视频编解码器，取自原机 12.5.8。

解码器对应内核 AppleVXD393，用户态接口从 12 到 17 没变；登记给 VideoToolbox 的接口表版本和 15.8.8 的一样。
编码器对应从 12.5.8 搬来的 AppleVXE380，16、17 自带的 H264H7 要 A8 起的 AppleAVE（原因见 venc.py）。
"""
from patches.system.ios16.rootfs import media


class Media(media.Media):
    id = "rootfs.media"
    note = "12.5.8 的 H264H6、MP4VH6 解码器和 H264H4 编码器"
    libraries = (
        "/System/Library/VideoDecoders/H264H6.videodecoder",
        "/System/Library/VideoDecoders/MP4VH6.videodecoder",
        "/System/Library/VideoEncoders/H264H4.videoencoder",
    )
