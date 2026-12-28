"""IMG4 / IM4P 的拆装。

IMG4 = SEQUENCE(IA5 "IMG4", IM4P, [0] IM4M)
IM4P = SEQUENCE(IA5 "IM4P", IA5 类型, IA5 说明, OCTET 载荷, [OCTET keybag], [SEQUENCE 压缩方式], [[0] 附加信息])
"""
import struct
import zlib

from . import lz

SEQUENCE, STRING, OCTET, TICKET = 0x30, 0x16, 0x04, 0xa0
KERNEL_HEADER = 0x180


def _read(data, at=0):
    """at 处的 DER 项 → (标签, 内容起点, 终点)。"""
    size, start = data[at + 1], at + 2
    if size & 0x80:
        start += size & 0x7f
        size = int.from_bytes(data[at + 2:start], "big")
    if start + size > len(data):
        raise ValueError("DER 数据不完整")
    return data[at], start, start + size


def _wrap(tag, *parts):
    size = sum(map(len, parts))
    raw = size.to_bytes((size.bit_length() + 7) // 8 or 1, "big")
    return b"".join((bytes([tag]), raw if size < 0x80 else bytes([0x80 | len(raw)]) + raw, *parts))


def _children(data):
    """SEQUENCE 里各项的原始字节。"""
    tag, at, end = _read(data)
    if tag != SEQUENCE:
        raise ValueError("不是 IMG4 / IM4P")
    items = []
    while at < end:
        after = _read(data, at)[2]
        items.append(data[at:after])
        at = after
    return items


def _body(item):
    _, start, end = _read(item)
    return item[start:end]


def im4p(data):
    """IMG4 里的 IM4P；本来就是 IM4P 的原样返回。"""
    items = _children(data)
    if _body(items[0]) == b"IMG4":
        return items[1]
    if _body(items[0]) != b"IM4P":
        raise ValueError("不是 IMG4 / IM4P")
    return data[:_read(data)[2]]


def kind(data):
    """四个字母的类型。"""
    return _body(_children(im4p(data))[1]).decode()


def ticket(data):
    """IMG4 里的 IM4M。"""
    item = next((item for item in _children(data)[2:] if item[0] == TICKET), None)
    if item is None:
        raise ValueError("IMG4 里没有 IM4M")
    return _body(item)


def payload(data):
    """没解压的载荷。"""
    return _body(_children(im4p(data))[3])


def extract(data):
    """解压好的载荷（内核尾部的 watchtower 不算）。"""
    items = _children(im4p(data))
    raw = _body(items[3])
    scheme = next((item for item in items[4:] if item[0] == SEQUENCE), None)
    if scheme:
        method, size = (int.from_bytes(_body(item), "big") for item in _children(scheme))
        if method != 1:
            raise ValueError(f"不认识的压缩方式 {method}")
        return lz.lzfse_decompress(raw, size)
    if raw[:8] == b"complzss":
        check, size, packed = struct.unpack_from(">3I", raw, 8)
        out = lz.lzss_decompress(raw[KERNEL_HEADER:KERNEL_HEADER + packed], size)
        if zlib.adler32(out) != check:
            raise ValueError("complzss 校验和不符")
        return out
    return raw


def sign(raw, tag, im4m):
    """裸数据 → IMG4。"""
    return _join(_wrap(SEQUENCE, _wrap(STRING, b"IM4P"), _wrap(STRING, tag.encode()), _wrap(STRING, b"Unknown"), _wrap(OCTET, raw)), im4m)


def personalize(data, im4m, tag=None, replacement=None):
    """给 IM4P（或 IMG4）换上 im4m。tag：改类型；replacement：换载荷（已经压缩好的）。"""
    package = im4p(data)
    if tag or replacement is not None:
        items = _children(package)
        if tag:
            items[1] = _wrap(STRING, tag.encode())
        if replacement is not None:
            items[3:] = [_wrap(OCTET, replacement), *(item for item in items[4:] if item[0] != SEQUENCE)]
        package = _wrap(SEQUENCE, *items)
    return _join(package, im4m)


def _join(package, im4m):
    return _wrap(SEQUENCE, _wrap(STRING, b"IMG4"), package, _wrap(TICKET, im4m))


def split(data):
    """依次排列的 IMG4 → [(类型, 字节)]，遇到别的内容（结束标记、残留数据）停。"""
    items, at = [], 0
    while True:
        try:
            end = _read(data, at)[2]
            items.append((kind(data[at:end]), data[at:end]))
        except (ValueError, IndexError):
            return items
        at = end


def compress_kernel(raw):
    """内核 → complzss。"""
    packed = lz.lzss_compress(raw)
    return struct.pack(">8s4I", b"complzss", zlib.adler32(raw), len(raw), len(packed), 1).ljust(KERNEL_HEADER, b"\0") + packed


def watchtower(data):
    """原版内核载荷在 complzss 后面还有一段（12.5.8 是 0xC000 字节的小 Mach-O）。新内核后面也要接上，
    否则 iBoot 停在 validate kernelcache。"""
    raw = payload(data)
    if raw[:8] != b"complzss":
        raise ValueError("原版内核不是 complzss")
    return raw[KERNEL_HEADER + struct.unpack_from(">I", raw, 16)[0]:]
