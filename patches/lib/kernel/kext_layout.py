"""旧式 prelinked KC 的 kext 布局：在现有 KC 的填充区里分配 donor 段、核对 kext 头链、压紧 prelink plist。"""
from operator import itemgetter
import xml.etree.ElementTree as ET
import re
import struct

import numpy as np

AGGREGATE_HOSTS = frozenset({'__PRELINK_TEXT', '__PLK_TEXT_EXEC', '__PRELINK_DATA'})
MACH_MAGICS = (0xfeedfacf, 0xcffaedfe)
LC_SEGMENT_64, LC_SEGMENT_SPLIT_INFO = 0x19, 0x1e


class Claims(list):
    """占用清单 [(起, 止, 谁)]，另带一大批 8 字节的指针槽（points，升序数组）：几十万个，逐条列出来太慢。"""

    def __init__(self, items=(), points=None):
        super().__init__(items)
        self.points = np.asarray(points if points is not None else getattr(items, 'points', ()), np.uint64)

    def copy(self):
        return Claims(self, self.points)


def check_region(va, size, host_va, host_bytes, claims):
    if va < host_va or va + size > host_va + len(host_bytes):
        raise ValueError('region is not file-backed by its host segment')
    for start, end, owner in claims:
        if va < end and start < va + size:
            raise ValueError(f'region is claimed by {owner}: {start:#x}..{end:#x}')
    points = getattr(claims, 'points', None)
    if points is not None and len(points):
        i = int(np.searchsorted(points, np.uint64(max(va - 7, 0))))
        if i < len(points) and int(points[i]) < va + size:
            raise ValueError(f'region is claimed by a KASLR slot: {int(points[i]):#x}')
    if host_bytes[va - host_va:va - host_va + size].strip(b'\0'):
        raise ValueError('region is not zero padding')


def compact_plist(xml):
    root = ET.fromstring(xml)
    for element in root.iter():
        if element.tail and not element.tail.strip():
            element.tail = None
        if element.tag in ('dict', 'array', 'plist') and element.text and not element.text.strip():
            element.text = None
    out = ET.tostring(root, encoding='utf-8', short_empty_elements=False)
    # 内核 OSUnserializeXML 只认 <true/> / <false/>，<true></true> 是语法错误（整份 prelink plist 作废）
    return out.replace(b'<true></true>', b'<true/>').replace(b'<false></false>', b'<false/>')


def _align64(value):
    return (value + 63) & ~63


def prelink_text_chain(target):
    """Walk __PRELINK_TEXT.__text exactly like XNU 8020 kalloc_type_view_parse.

    iOS 15 enumerates kexts of a classic split KC by chaining Mach-O headers:
    next = header + align64(__TEXT.filesize) (align64(sizeofcmds) without
    __TEXT). A word that is neither a Mach-O magic nor zero panics the kernel
    ("couldn't find kext"); a zero word silently ends the walk, hiding every
    later kext. Returns (headers, tail); tail is the first zero word, i.e. the
    only address where a new kext header may be appended.
    """
    seg = next((s for s in target.segs if s['name'] == '__PRELINK_TEXT'), None)
    if seg is None or not seg['sections']:
        raise ValueError('KC has no __PRELINK_TEXT.__text')
    cursor, end = seg['sections'][0]['addr'], seg['sections'][0]['addr'] + seg['sections'][0]['size']
    headers = []
    while cursor + 4 <= end:
        magic = struct.unpack('<I', target.read(cursor, 4))[0]
        if magic == 0:
            break
        if magic not in MACH_MAGICS:
            raise ValueError(f'__PRELINK_TEXT header chain broken at {cursor:#x}: {magic:#x} is not a Mach-O header')
        ncmds, sizeofcmds = struct.unpack('<II', target.read(cursor + 16, 8))
        pos, text_fs, split = cursor + 32, 0, False
        for _ in range(ncmds):
            if pos + 8 > end:
                break
            cmd, size = struct.unpack('<II', target.read(pos, 8))
            if cmd == LC_SEGMENT_SPLIT_INFO:
                split = True
            elif cmd == LC_SEGMENT_64 and target.read(pos + 8, 16).rstrip(b'\0') == b'__TEXT':
                text_fs = struct.unpack('<Q', target.read(pos + 48, 8))[0]
            pos += size
        if text_fs and not split:
            raise ValueError(f'kext header {cursor:#x} lacks LC_SEGMENT_SPLIT_INFO')
        step = _align64(text_fs or sizeofcmds)
        if not step:
            raise ValueError(f'kext header {cursor:#x} has a zero chain step')
        headers.append(dict(address=cursor, text_filesize=text_fs, step=step))
        cursor += step
    return headers, cursor


def allocate_text_tail(target, size, claims=(), tail=None):
    """Place a new kext header (+__TEXT, ``size`` bytes) at the end of the header chain.
    ``tail`` overrides the chain tail when several kexts are laid out before any of them is written
    (the caller then passes the previous kext's tail + its aligned size)."""
    seg = next(s for s in target.segs if s['name'] == '__PRELINK_TEXT')
    end = seg['sections'][0]['addr'] + seg['sections'][0]['size']
    chain_tail = prelink_text_chain(target)[1]
    tail = chain_tail if tail is None else tail
    span = _align64(size)
    if tail & 63 or tail + span > end:
        raise ValueError(f'no room at __PRELINK_TEXT header-chain tail {tail:#x} for {size:#x}')
    if target.read(tail, span).strip(b'\0'):
        raise ValueError(f'__PRELINK_TEXT header-chain tail {tail:#x} is not zero padding')
    points = getattr(claims, 'points', ())
    if any(tail < hi and lo < tail + span and not str(owner).endswith(' allocated') for lo, hi, owner in claims) or \
            len(points) and bool(((points > np.uint64(tail - 8)) & (points < np.uint64(tail + span))).any()):
        raise ValueError(f'__PRELINK_TEXT header-chain tail {tail:#x} overlaps an existing claim')
    return tail


def verify_header_chain(kernel, expected=()):
    """Raise unless every __PRELINK_TEXT kext header is reachable like the kernel does.

    A kext in the plist whose executable lives in __PRELINK_TEXT but is off the
    chain (misaligned or after a zero gap) is exactly the s45 panic. ``expected``
    bundles must be on the chain with a __TEXT filesize equal to their plist size.
    Synthetic kernels without __PRELINK_TEXT are skipped.
    """
    if not any(s['name'] == '__PRELINK_TEXT' and s['sections'] for s in kernel.segs):
        return []
    headers, _ = prelink_text_chain(kernel)
    seg = next(s for s in kernel.segs if s['name'] == '__PRELINK_TEXT')
    on_chain = {h['address']: h for h in headers}
    for bundle, info in kernel.kexts.items():
        address = info.get('_PrelinkExecutableLoadAddr')
        if address is not None and seg['vm'] <= address < seg['vm'] + seg['vs'] and address not in on_chain:
            raise ValueError(f'{bundle}: header {address:#x} is not on the __PRELINK_TEXT chain')
    for bundle in expected:
        info = kernel.kexts[bundle]
        header = on_chain.get(info['_PrelinkExecutableLoadAddr'])
        if header is None:
            raise ValueError(f'{bundle}: header is not on the __PRELINK_TEXT chain')
        if header['text_filesize'] != info.get('_PrelinkExecutableSize'):
            raise ValueError(f'{bundle}: __TEXT filesize {header["text_filesize"]:#x} != '
                             f'_PrelinkExecutableSize {info.get("_PrelinkExecutableSize"):#x}')
    return headers


def _bounds(claims):
    """claims 的起点、终点数组。"""
    starts, ends = (np.fromiter(map(itemgetter(k), claims), np.uint64, len(claims)) for k in (0, 1))
    points = getattr(claims, 'points', None)
    if points is None:
        return starts, ends
    return np.concatenate((points, starts)), np.concatenate((points + np.uint64(8), ends))


def _gaps(low, high, claims, bounds=None):
    """Unclaimed [start, end) runs of [low, high), ascending (complement of the claims' union).
    bounds：已经算好的 _bounds(claims)，同一份 claims 反复查时省掉重建。"""
    starts, ends = bounds or _bounds(claims)
    keep = (ends > low) & (starts < high)
    order = np.argsort(starts[keep], kind='stable')
    starts, ends = starts[keep][order], np.maximum.accumulate(ends[keep][order])
    if len(starts):                                          # 只留下前面真有空隙的那些
        opens = np.append(True, starts[1:] > ends[:-1])
        ends = np.append(ends[:-1][opens[1:]], ends[-1])
        starts = starts[opens]
    starts, ends = starts.tolist(), ends.tolist()
    cursor = low
    for start, reach in zip(starts, ends):
        if start > cursor:
            yield cursor, min(start, high)
        cursor = max(cursor, reach)
        if cursor >= high:
            return
    if cursor < high:
        yield cursor, high


def written_spans(stock, current, low, high, claims):
    """[low, high) 的每个空隙里，前面步骤写过代码的整段（第一处改动到最后一处，按 16 对齐）。

    里面剩下的零可能是人家的 .space 或零常量，不能再当空闲区分出去。
    """
    for start, end in _gaps(low, high, claims):
        changed = np.flatnonzero(np.frombuffer(stock.read(start, end - start), np.uint8) !=
                                 np.frombuffer(current.read(start, end - start), np.uint8))
        if len(changed):
            yield max(start, start + int(changed[0]) & ~15), min(end, start + int(changed[-1]) + 16 & ~15)


def _standing(target):
    """内核自己的占用：各 kext 的段、指针槽、内核本体的节。同一份内核反复分配时只算一次。"""
    known = target.__dict__.get('_standing')
    if known is None or known[0] is not target.data or isinstance(target.data, bytearray):
        claims = Claims(target.claims(), sorted(target.slide_slots()))
        for host in target.segs:
            if host['name'] not in AGGREGATE_HOSTS:
                claims += [(s['addr'], s['addr'] + s['size'], 'kernel/' + s['name'])
                           for s in host['sections'] if s['size']]
        known = target._standing = target.data, claims, _bounds(claims)
    return known[1:]


def allocate_layout(donor, target, bundle, *, text_host='__PRELINK_TEXT', reserved=(), text_tail=None, replaces=False):
    """Return {donor_segment: (new_va, host)}; never grow or write the KC.

    Aggregate prelink sections cover many kexts: individual kext claims delimit
    free areas. Kernel-owned sections are reserved, not mistaken for free data.
    Const can fall back to writable prelink storage when its safe tail is full.
    """
    if bundle in target.kexts and not replaces:           # replaces：同 id 的原版随后会从 prelink 信息里剥掉
        raise ValueError(f'{bundle}: already present')
    claims, standing = _standing(target)
    claims = claims.copy()
    claims += reserved
    hosts = {s['name']: s for s in target.segs}
    rules = {
        '__TEXT': (text_host,),
        '__TEXT_EXEC': ('__PLK_TEXT_EXEC', '__TEXT_EXEC'),
        '__DATA_CONST': ('__DATA_CONST', '__PRELINK_DATA'),
        '__DATA': ('__PRELINK_DATA',),
    }
    locations = {}
    bounds = tuple(np.append(old, new) for old, new in zip(standing, _bounds(list(reserved))))
    for piece in donor.ksegments(bundle):
        name, size = piece['name'], piece['vs']
        if not size or name == '__LINKEDIT':
            continue
        if name not in rules:
            raise ValueError(f'{bundle}: unsupported donor segment {name}')
        found = None
        for host_name in rules[name]:
            host = hosts.get(host_name)
            if host is None:
                continue
            if name == '__TEXT_EXEC' and not host['prot'] & 4:
                continue
            if (name == '__DATA' or name == '__TEXT' and text_host == '__PRELINK_DATA') and not host['prot'] & 2:
                continue
            low, high = host['vm'], host['vm'] + host['fs']
            if name == '__TEXT' and host_name == '__PRELINK_TEXT':
                # XNU 15 chains kext headers; first-fit padding would be unreachable.
                if piece['vs'] != piece.get('fs', piece['vs']):
                    raise ValueError(f'{bundle}: __TEXT is not fully file-backed')
                found = (allocate_text_tail(target, size, claims, text_tail), host_name)
                break
            for start, end in _gaps(low, high, claims, bounds):
                if end - start < size:
                    continue
                for match in re.finditer(rb'\0{%d,}' % size, target.read(start, end - start)):
                    address = (start + match.start() + 15) & ~15
                    if address + size <= start + match.end():
                        check_region(address, size, low, target.read(low, host['fs']), claims)
                        found = (address, host_name)
                        break
                if found:
                    break
            if found:
                break
        if not found:
            raise ValueError(f'{bundle}: no unclaimed zero padding for {name} ({size:#x})')
        locations[name] = found
        claims.append((found[0], found[0] + size, bundle + '/' + name + ' allocated'))
        bounds = tuple(np.append(old, np.uint64(v)) for old, v in zip(bounds, claims[-1]))
    return locations
