"""Strict dependency records for thin/fat arm64 files (including LC_RPATH)."""
from pathlib import Path
import struct

MAGICS = {b'\xcf\xfa\xed\xfe', b'\xca\xfe\xba\xbe', b'\xbe\xba\xfe\xca',
          b'\xca\xfe\xba\xbf', b'\xbf\xba\xfe\xca'}


def is_macho(path):
    try:
        with Path(path).open('rb') as stream:
            return stream.read(4) in MAGICS
    except OSError:
        return False


def loads(path):
    data = Path(path).read_bytes()
    if data[:4] in MAGICS - {b'\xcf\xfa\xed\xfe'}:
        endian = '>' if data[:4] in (b'\xca\xfe\xba\xbe', b'\xca\xfe\xba\xbf') else '<'
        wide = data[:4] in (b'\xca\xfe\xba\xbf', b'\xbf\xba\xfe\xca')
        count = struct.unpack_from(endian + 'I', data, 4)[0]
        slices = []
        for i in range(count):
            at = 8 + i * (32 if wide else 20)
            cpu = struct.unpack_from(endian + 'I', data, at)[0]
            off, size = struct.unpack_from(endian + ('QQ' if wide else 'II'), data, at + 8)
            if cpu == 0x100000c:
                slices.append(data[off:off + size])
        if not slices:
            raise ValueError(f'{path}: fat file has no arm64 slice')
        data = slices[0]
    if data[:4] != b'\xcf\xfa\xed\xfe':
        raise ValueError(f'{path}: unsupported Mach-O')
    count, length = struct.unpack_from('<II', data, 16)
    at, result, rpaths = 32, [], []
    for _ in range(count):
        kind, size = struct.unpack_from('<II', data, at)
        if size < 8 or at + size > 32 + length or at + size > len(data):
            raise ValueError(f'{path}: invalid load command')
        if kind in (0xc, 0x80000018, 0x8000001f, 0x20, 0x80000023, 0x8000001c):
            off = struct.unpack_from('<I', data, at + 8)[0]
            if off >= size or b'\0' not in data[at + off:at + size]:
                raise ValueError(f'{path}: invalid load path')
            name = data[at + off:at + size].split(b'\0', 1)[0].decode()
            if kind == 0x8000001c:
                rpaths.append(name)
            else:
                result.append(dict(path=name, weak=kind == 0x80000018, kind=kind))
        at += size
    return result, rpaths


# __LINKEDIT 里各块的标准次序：(加载命令, 偏移所在字段, 每项字节数)；大小在偏移后面 4 字节
_LINKEDIT = (*((0x80000022, field, 1) for field in range(8, 48, 8)),                      # rebase、bind、weak、lazy、export
             (0xb, 72, 8), (0x1e, 8, 1), (0x26, 8, 1), (0x29, 8, 1), (0x2b, 8, 1), (0x2e, 8, 1),
             (2, 8, 16), (0xb, 64, 8), (0xb, 56, 4), (2, 16, 1))                           # 符号表、外部重定位、间接符号、字符串


def order_linkedit(data):
    """去掉旧签名，并把 __LINKEDIT 里的各块按标准次序紧挨着排好。
    旧版 codesign（macOS 10.15）只认这个次序，否则报 file not in an order that can be processed。"""
    commands, link, at = {}, None, 32
    area = bytearray()
    count, size = struct.unpack_from("<II", data, 16)
    for _ in range(count):
        kind, length = struct.unpack_from("<II", data, at)
        if kind == 0x1d:
            count -= 1
        else:
            commands[kind] = len(area)
            if kind == 0x19 and data[at + 8:at + 24].rstrip(b"\0") == b"__LINKEDIT":
                link = len(area)
            area += data[at:at + length]
        at += length
    if commands.keys() & {0x22, 0x80000033, 0x80000034}:
        raise ValueError("只处理 LC_DYLD_INFO_ONLY 格式的库")
    vmsize, start = struct.unpack_from("<QQ", area, link + 32)
    tail = bytearray()
    for kind, field, unit in _LINKEDIT:
        if kind not in commands:
            continue
        where = commands[kind] + field
        offset, number = struct.unpack_from("<II", area, where)
        block = data[offset:offset + number * unit]
        if unit == 1:                                     # 都以 0 结尾，补零不改变内容；补齐后下一块才紧挨着
            block += bytes(-(len(tail) + len(block)) % (16 if kind == 2 else 8))
            number = len(block)
        struct.pack_into("<II", area, where, start + len(tail) if number else 0, number)
        tail += block
    struct.pack_into("<QQQ", area, link + 32, max(vmsize, (len(tail) + 0x3fff) & ~0x3fff), start, len(tail))
    head = data[:16] + struct.pack("<II", count, len(area)) + data[24:32] + area
    return bytes(head + bytes(32 + size - len(head)) + data[32 + size:start] + tail)
