#!/usr/bin/env python3
"""从用户自己的 iPadOS 15.8.8 系统镜像取 J81 的 spp3 参数：fetch_params.py <098-68727-067.dmg> <输出 plist>。只在 macOS 上用，不挂载镜像。

构建时用的是挂载好的 rootfs（impl/rootfs/speaker_dsp.py）；这里给离线试算单独取一份，省得为一个 1.8 KB 的文件挂载。
做法：并行解开 UDIF 的 LZFSE 块，在 APFS 叶子节点里按目录项找文件名对应的 inode，再取该 inode 内嵌的 com.apple.decmpfs 数据。
产物是 Apple 的文件，不能提交。
"""
import ctypes
import hashlib
import mmap
import plistlib
import struct
import sys
from concurrent.futures import ThreadPoolExecutor

NAME = b"j81-aufx-spp3-appl.plist"
SHA256 = "8660eea8393268b1b95e873d9c923f0e418c4ef1e573f432e17ea7912126821b"
RAW, LZFSE, LZMA = 1, 0x80000007, 0x80000008
NODE = 4096


def runs(image):
    trailer = image[-512:]
    if trailer[:4] != b"koly":
        raise SystemExit("不是 UDIF 镜像")
    data_fork, = struct.unpack_from(">Q", trailer, 0x18)
    offset, length = struct.unpack_from(">QQ", trailer, 0xD8)
    out = []
    for block in plistlib.loads(image[offset:offset + length])["resource-fork"]["blkx"]:
        table = block["Data"]
        first, = struct.unpack_from(">Q", table, 8)
        base, = struct.unpack_from(">Q", table, 24)
        for i in range(struct.unpack_from(">I", table, 200)[0]):
            kind, _, sector, count, start, size = struct.unpack_from(">IIQQQQ", table, 204 + 40 * i)
            if kind in (RAW, LZFSE):
                out.append((first + sector, count * 512, data_fork + base + start, size, kind))
            elif kind == LZMA:
                raise SystemExit("不支持 LZMA 压缩的镜像")
    return out


def leaves(data):
    """解开的块里的 APFS 叶子节点（变长键值）的 (键, 值)。"""
    for at in range(0, len(data) - NODE + 1, NODE):
        node = data[at:at + NODE]
        if node[24] not in (2, 3) or node[28] != 0x0E:       # 文件系统树的节点
            continue
        flags, level, count, toc, toc_size = struct.unpack_from("<HHIHH", node, 32)
        if level or flags & 4 or count > 400:
            continue
        keys, values = 56 + toc + toc_size, NODE - (40 if flags & 1 else 0)
        for i in range(count):
            k, klen, v, vlen = struct.unpack_from("<HHHH", node, 56 + toc + 8 * i)
            key, value = node[keys + k:keys + k + klen], node[values - v:values - v + vlen]
            if len(key) >= 8 and len(value) >= 8:
                yield key, value


def main(image_path, out_path):
    lib = ctypes.CDLL("/usr/lib/libcompression.dylib")
    lib.compression_decode_buffer.restype = ctypes.c_size_t
    lib.compression_decode_buffer.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_int]
    with open(image_path, "rb") as f:
        image = mmap.mmap(f.fileno(), 0, prot=mmap.PROT_READ)

    def scan(run):
        _, size, start, length, kind = run
        data = image[start:start + length]
        if kind == LZFSE:
            buffer = ctypes.create_string_buffer(size)
            size = lib.compression_decode_buffer(buffer, size, data, length, None, 0x801)
            data = buffer.raw[:size]
        inodes, files = set(), {}
        if NAME not in data and b"com.apple.decmpfs" not in data:
            return inodes, files
        for key, value in leaves(data):
            ident, = struct.unpack_from("<Q", key)
            if ident >> 60 == 9 and key[12:].rstrip(b"\0") == NAME:
                inodes.add(struct.unpack_from("<Q", value)[0])
            elif ident >> 60 == 4 and key[10:].rstrip(b"\0") == b"com.apple.decmpfs" and b"bplist00" in value and b"x_lim" in value:
                files[ident & (1 << 60) - 1] = value[value.index(b"bplist00"):]
        return inodes, files

    names, found = set(), {}
    with ThreadPoolExecutor(6) as pool:
        for inodes, files in pool.map(scan, runs(image)):
            names |= inodes
            found.update(files)
    found = {k & (1 << 60) - 1: v for k, v in found.items()}
    match = {hashlib.sha256(found[k & (1 << 60) - 1]).hexdigest(): found[k & (1 << 60) - 1] for k in names if k & (1 << 60) - 1 in found}
    if set(match) != {SHA256}:
        raise SystemExit(f"J81 的 spp3 参数与 15.8.8（19H422）的不符：{sorted(match) or '没找到'}")
    with open(out_path, "wb") as out:
        out.write(match[SHA256])
    print(f"{out_path}：{len(match[SHA256])} 字节，sha256 {SHA256}")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    main(*sys.argv[1:])
