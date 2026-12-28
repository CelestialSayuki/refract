"""LZSS（内核、开机图）和 LZFSE（设备树、新内核）编解码，实现在 lz.c。"""
import ctypes
import functools
import os
from ctypes import c_char_p, c_int, c_int64, c_void_p
from pathlib import Path

from . import native

_CALL = (c_int64, [c_char_p, c_int64, c_void_p, c_int64])


@functools.cache
def _library():                             # 用到才编译
    return native.load(Path(__file__).with_name("lz.c"), {
        "lzss_encode": (c_int64, [c_char_p, c_int64, c_void_p, c_int]), "lzss_decode": _CALL, "lzfse_decode": _CALL})


def _decode(name, data, size):
    out = ctypes.create_string_buffer(size + 1)
    if getattr(_library(), name)(bytes(data) + bytes(8), len(data), out, size) != size:
        raise ValueError(f"压缩数据损坏，或解出来不是 {size} 字节")
    return memoryview(out)[:size].tobytes()


def lzss_compress(data):
    """4096 窗口、匹配 3～18 字节。只引用已经输出过的字节，与窗口初值无关。"""
    out = ctypes.create_string_buffer(len(data) + len(data) // 8 + 8)
    size = _library().lzss_encode(bytes(data), len(data), out, min(os.cpu_count() or 1, 16))
    return memoryview(out)[:size].tobytes()


def lzss_decompress(data, size):
    return _decode("lzss_decode", data, size)


def lzfse_decompress(data, size):
    return _decode("lzfse_decode", data, size)
