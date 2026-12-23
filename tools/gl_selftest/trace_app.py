#!/usr/bin/env python3
"""给程序的副本加一条加载命令（LC_LOAD_DYLIB），启动时带上跟踪库：trace_app.py <原程序> <输出> <设备上的库路径>

只收单架构 64 位 Mach-O；加载命令后面的空隙不够时停下。改完要重新签名（trace_app.sh）。
"""
import struct
import sys

LC_SEGMENT_64, LC_LOAD_DYLIB = 0x19, 0xC


def add_dylib(data, path):
    data = bytearray(data)
    if struct.unpack_from("<I", data)[0] != 0xFEEDFACF:
        raise ValueError("不是单架构的 64 位 Mach-O")
    count, size = struct.unpack_from("<II", data, 16)
    end, first, pos = 32 + size, len(data), 32
    for _ in range(count):
        cmd, length = struct.unpack_from("<II", data, pos)
        if cmd == LC_SEGMENT_64:
            for i in range(struct.unpack_from("<I", data, pos + 64)[0]):
                offset = struct.unpack_from("<I", data, pos + 72 + i * 80 + 48)[0]
                if offset:                                   # 0 是不占文件的节（__bss 之类）
                    first = min(first, offset)
        pos += length
    name = path.encode() + b"\0"
    length = (24 + len(name) + 7) & ~7
    if end + length > first or any(data[end:end + length]):
        raise ValueError("加载命令后面没有足够的空隙")
    data[end:end + length] = (struct.pack("<IIIIII", LC_LOAD_DYLIB, length, 24, 0, 0x10000, 0x10000) + name).ljust(length, b"\0")
    struct.pack_into("<II", data, 16, count + 1, size + length)
    return bytes(data)


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    with open(sys.argv[1], "rb") as f:
        out = add_dylib(f.read(), sys.argv[3])
    with open(sys.argv[2], "wb") as f:
        f.write(out)
