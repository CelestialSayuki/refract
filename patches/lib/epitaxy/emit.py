"""把搬好的 kext 写进旧式 prelinked KC：指针、Mach-O 头、KASLR 槽表、prelink plist。

pieces 是各段的搬迁表：dict(name=段名, old=旧地址, size=大小, new=新地址)，落点比内容大时加 slot_size。同一段切成几块时，每块一条、name 相同，
缓冲区仍按段名合成一个（块按 old 从低到高排）。只写传进来的缓冲区，不碰输入内核对象。
"""
import base64
import plistlib
import re
import struct

import numpy as np

from patches.lib.kernel.kext_layout import compact_plist

KASLR_KEY = b'<key>_PrelinkLinkKASLROffsets</key>'
SEGMENT = 0x19
KMOD_ADDRESS, KMOD_START, KMOD_STOP = 0x9c, 0xb4, 0xbc      # kmod_info 里的三个指针


# ------------------------------------------------------------------ 指针

def kmod_plan(kmod, source_slots, remap):
    fields = [kmod + off for off in (KMOD_ADDRESS, KMOD_START, KMOD_STOP)]
    if fields[0] in source_slots:
        raise ValueError('kmod_info.address must be slid by OSKext only')
    if not all(field in source_slots for field in fields[1:]):
        raise ValueError('packed start/stop missing from donor KASLR table')
    return {field: remap(field) for field in fields}, [remap(field) for field in fields[1:]]


def _bases(pieces):
    """段名 → 该段缓冲区对应的旧起点（切成几块时取最低的一块）。"""
    base = {}
    for p in pieces:
        base[p['name']] = min(p['old'], base.get(p['name'], p['old']))
    return base


def relocate_pointers(donor, buffers, pieces, slots, kmod, remap):
    """改写施主 KASLR 表里的指针（slots）和 kmod_info.address。返回逐条记录。"""
    kmod_plan(kmod, slots, remap)
    base = _bases(pieces)
    slid, refs = set(slots), []
    for slot in slots + [kmod + KMOD_ADDRESS]:
        p = next(p for p in pieces if p['old'] <= slot and slot + 8 <= p['old'] + p['size'])
        old = struct.unpack('<Q', donor.read(slot, 8))[0]
        new = remap(old)
        struct.pack_into('<Q', buffers[p['name']], slot - base[p['name']], new)
        refs.append(dict(slot=slot, new_slot=remap(slot), old=old, new=new, coalesced_slide=slot in slid))
    return refs


def check_unaccounted(donor, pieces, accounted):
    """数据段里看着像内核地址、却不在施主 KASLR 表里的 8 字节字：漏搬的指针，直接报错。"""
    for p in pieces:
        raw = donor.read(p['old'], p['size'])
        for offset in range(0, len(raw) - 7, 4):
            value = struct.unpack_from('<Q', raw, offset)[0]
            if 0xfffffff000000000 <= value < 0xfffffff010000000 and p['old'] + offset not in accounted:
                raise ValueError(f'施主有未登记的绝对地址指针 {p["old"] + offset:#x} -> {value:#x}')


def store_pieces(target, data, buffers, pieces):
    base = _bases(pieces)
    for p in pieces:
        size = p.get('slot_size', p['size'])
        start = p['old'] - base[p['name']]
        raw = buffers[p['name']][start:start + size]
        if len(raw) != size:
            raise ValueError(f'{p["name"]}: 缓冲区 {len(raw):#x} 与分配的 {size:#x} 不符')
        at = target.offset(p['new'], size)
        data[at:at + size] = raw


# ------------------------------------------------------------------ Mach-O 头

def rebase_segment(raw, target, piece, remap):
    """施主的 LC_SEGMENT_64 改成新地址：段的地址/大小/文件偏移，和每个节的地址/文件偏移。"""
    raw = bytearray(raw)
    size = piece.get('slot_size', piece['size'])
    struct.pack_into('<QQQQ', raw, 24, piece['new'], size, target.offset(piece['new'], size), size)
    for i in range(struct.unpack_from('<I', raw, 64)[0]):
        at = 72 + 80 * i
        new = remap(struct.unpack_from('<Q', raw, at + 32)[0])
        struct.pack_into('<Q', raw, at + 32, new)
        if struct.unpack_from('<I', raw, at + 48)[0]:
            struct.pack_into('<I', raw, at + 48, target.offset(new))
    return bytes(raw)


def empty_segment(raw):
    """没有内容可搬的段（__LINKEDIT 或本来就是空段）：地址和大小清零。有内容却没给落点的段是漏搬，报错。"""
    name = raw[8:24].rstrip(b'\0').decode()
    if name != '__LINKEDIT' and struct.unpack_from('<Q', raw, 32)[0]:
        raise ValueError(f'施主段 {name} 有内容却没有搬')
    return raw[:24] + bytes(32) + raw[56:]


def rewrite_header(donor, target, bundle, text, pieces, remap, special=None):
    """施主 kext 的加载命令逐条改好写进 text（__TEXT 的缓冲区）。命令总长必须不变，后面紧跟着施主的字符串。

    special：{段名: 函数(raw) -> raw}，这些段的命令由移植自己写；其余段按 pieces 改址。
    """
    by_name = {p['name']: p for p in reversed(pieces)}
    out = []
    for command, raw in donor.commands(donor.offset(donor.kexts[bundle]['_PrelinkExecutableLoadAddr'])):
        if command == SEGMENT:
            name = raw[8:24].rstrip(b'\0').decode()
            if special and name in special:
                raw = special[name](raw)
            elif name in by_name:
                raw = rebase_segment(raw, target, by_name[name], remap)
            else:
                raw = empty_segment(raw)
        out.append(bytes(raw))
    encoded = b''.join(out)
    if len(encoded) != struct.unpack_from('<I', text, 20)[0]:
        raise ValueError(f'{bundle}: 加载命令总长变了，会盖住后面的字符串')
    text[32:32 + len(encoded)] = encoded


# ------------------------------------------------------------------ KASLR 槽表与 plist

def slot_table(kernel, slots):
    """_PrelinkLinkKASLROffsets 的内容：个数 + 各槽相对 __PRELINK_TEXT 起点的偏移。"""
    base = next(s['vm'] for s in kernel.segs if s['name'] == '__PRELINK_TEXT')
    slots = np.asarray(slots, np.uint64)
    if len(slots) and not base <= int(slots.min()) <= int(slots.max()) < base + (1 << 32):
        raise ValueError('KASLR 槽超出 __PRELINK_TEXT 起的 32 位范围')
    return struct.pack('<I', len(slots)) + (slots - np.uint64(base)).astype('<u4').tobytes()


def replace_slots(xml, table):
    start = xml.index(b'>', xml.index(b'<data', xml.index(KASLR_KEY))) + 1
    return xml[:start] + base64.b64encode(table) + xml[xml.index(b'</data>', start):]


def with_slots(kernel, added, sort=False):
    """kernel.xml 加上新槽后的 plist。"""
    old, added = kernel.slot_array(), np.array(list(added), np.uint64)
    fresh = np.sort(added)
    if (fresh[1:] == fresh[:-1]).any() or len(fresh) and (fresh[np.minimum(np.searchsorted(fresh, old), len(fresh) - 1)] == old).any():
        raise ValueError('duplicate KASLR slot')
    slots = np.concatenate((old, added))
    return replace_slots(kernel.xml, slot_table(kernel, np.sort(slots) if sort else slots))


def store_plist(kernel, data, xml):
    """写回 __PRELINK_INFO，余下补零。返回 (plist 长度, 段容量)。"""
    info = next(s for s in kernel.segs if s['name'] == '__PRELINK_INFO')
    if len(xml) > info['fs']:
        raise ValueError(f'prelink plist {len(xml):#x} 超出 __PRELINK_INFO {info["fs"]:#x}')
    data[info['fo']:info['fo'] + info['fs']] = xml.ljust(info['fs'], b'\0')
    return len(xml), info['fs']


def add_slots(kernel, data, added, sort=False):
    """只往 KASLR 表加槽，kext 条目不动。"""
    store_plist(kernel, data, with_slots(kernel, added, sort))


def encode_entry(info, compact=False):
    """一个 kext 的 prelink 条目 → <dict>…</dict>。"""
    raw = plistlib.dumps(info, fmt=plistlib.FMT_XML, sort_keys=False)
    raw = raw[raw.index(b'<dict>'):raw.rindex(b'</dict>') + 7]
    return compact_plist(raw) if compact else raw


def _array_bounds(xml):
    """_PrelinkInfoDictionary 数组内容的 [起, 止)。"""
    start = xml.index(b'<array>', xml.index(b'_PrelinkInfoDictionary')) + 7
    depth = 1
    for m in re.finditer(rb'<(/?)array>', xml[start:]):
        depth += -1 if m.group(1) else 1
        if depth == 0:
            return start, start + m.start()
    raise ValueError('_PrelinkInfoDictionary 数组没有闭合')


def insert_entries(xml, blob, append=False):
    """append：放到数组末尾，原有 kext 顺序不变；否则放在最前。"""
    at = _array_bounds(xml)[1 if append else 0]
    return xml[:at] + blob + xml[at:]


def patch_plist(kernel, data, info, added, compact_added=False, append=False):
    """登记一个新 kext：KASLR 槽 + prelink 条目。"""
    xml = insert_entries(with_slots(kernel, added), encode_entry(info, compact_added), append)
    store_plist(kernel, data, xml)
