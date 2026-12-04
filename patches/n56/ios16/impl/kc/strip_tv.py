"""剥除 tvOS 16.6 J42d KC 里 N56 用不到的 kext，给 iPhone kext 移植腾空间。

  build(input_path, output_dir, optional=True) -> report  (report["output_kernel"])

只在 N56 设备树没有对应节点、且没有任何保留 kext 依赖（OSBundleLibraries）的叶子 kext 里选，
共两档：REMOVE（tvOS 专用硬件，全部 personality 都不匹配 N56 DT）与 OPTIONAL（tvOS 专用服务插件）。
对每个被剥除的 kext：
  * _PrelinkInfoDictionary 删掉整条；被删区里定义、被保留区引用的 ID 搬到第一个保留引用处；
  * _PrelinkLinkKASLROffsets 去掉落在其各段内的槽，首字计数同步；
  * 各段（__TEXT/__TEXT_EXEC/__DATA_CONST/__DATA）清零；
  * __PRELINK_TEXT 里的 Mach-O 头不能摘链（xnu 22 kalloc_type_view_parse 与 15 同规则：按 __TEXT.filesize
    对齐 64 逐个走，遇零字提前结束、遇非 Mach-O 字 panic），所以头改写成只剩 __TEXT（无 section）
    + LC_UUID/LC_SEGMENT_SPLIT_INFO 的桩，filesize 不变；这样链不断，也不会再解析到 __kalloc_type。
    桩区之后到下一个头之间全零，见 report["chain_holes"]（后续要在链里放新头，可原地替换桩，
    __TEXT.filesize 保持不变即可）。
保留区的引用（8 字节指针、b/bl、adrp 配对）扫到被剥除范围内就直接失败。
"""
import base64
import json
import re
import struct
from pathlib import Path

import numpy as np

from patches.n56.shared.impl.common.macho import Kernel

REMOVE = {
    "com.apple.driver.AppleANXDPTX": "tvOS HDMI/DP 发送器，personality 全是 displayport/lpdp-phy,*，N56 DT 无此节点",
    "com.apple.iokit.IODisplayPortFamily": "只被 ANXDPTX/STDP2700 依赖，nub 类 IODPDevice 只有它们会创建",
    "com.apple.driver.AppleSTDP2700": "tvOS HDMI 桥（DP 设备 pHDMIe / stdp2700-gpio），无依赖者",
    "com.apple.driver.AppleTVIR": "Apple TV 红外，IONameMatch=mcu，N56 DT 无 mcu",
    "com.apple.driver.AppleBluetoothRemote": "Siri Remote BT HID（VID 76 + 固定 PID），无依赖者",
    "com.apple.driver.AppleHSICEthernet": "Apple TV HSIC 以太网（lan0/lan1），N56 DT 无，无依赖者",
    "com.apple.driver.AppleExternalPowerMonitor": "pmon,1 经 OnboardSerial，N56 DT 无",
    "com.apple.driver.TiSerialFlasherIOCtrl": "Apple TV MCU 刷写（mcu/mcu-nmi），N56 DT 无",
    # tvOS 的 AppleBCMWLAN* 保留：BCM4345 由 wlan_4345 补芯片管理器分派（见该文件）。
}
OPTIONAL = {
    "com.apple.plugin.IOgPTPPlugin": "tvOS Wi-Fi TSN/gPTP 插件，只挂在 IO80211Controller / IOTimeSyncClockManager 之上，无依赖者",
}
HOSTS = ("__PRELINK_TEXT", "__PLK_TEXT_EXEC", "__PRELINK_DATA", "__PLK_DATA_CONST")
# FairPlayIOKit 的混淆代码里有 19 条 b 指向自身段外，其中一条落在 ANXDPTX 的 __TEXT_EXEC（跳距 5.6 MB，远超
# FairPlay 自己的 1.2 MB 段），是混淆死分支；预链接只按 OSBundleLibraries 解析符号，FairPlay 不依赖 ANXDPTX。
IGNORED_BRANCH_SOURCES = ("com.apple.driver.FairPlayIOKit",)
TAG = re.compile(rb'<(/?)([A-Za-z]+)([^<>]*?)(/?)>')
ID_ATTR = re.compile(rb'\bID="(\d+)"')
IDREF_ATTR = re.compile(rb'\bIDREF="(\d+)"')
KASLR_KEY = b'<key>_PrelinkLinkKASLROffsets</key><data>'
MASK = (1 << 64) - 1


# ------------------------------------------------------------------ 选择

def _libs(info):
    return {lib for key, value in info.items() if key.startswith('OSBundleLibraries') for lib in value}


def select(k, optional=True):
    chosen = dict(REMOVE)
    if optional:
        chosen.update(OPTIONAL)
    missing = sorted(set(chosen) - set(k.kexts))
    if missing:
        raise ValueError(f'KC 里没有这些 kext: {missing}')
    for bundle, info in k.kexts.items():
        if bundle in chosen:
            continue
        hit = sorted(_libs(info) & set(chosen))
        if hit:
            raise ValueError(f'{bundle} 依赖将被剥除的 {hit}')
    return chosen


def _ranges(k, bundles):
    out = []
    for bundle in bundles:
        for seg in k.ksegments(bundle):
            if seg['vs'] and seg['name'] != '__LINKEDIT':
                out.append((seg['vm'], seg['vm'] + seg['vs'], bundle, seg['name']))
    return sorted(out)


def _host(k, va):
    for seg in k.segs:
        if seg['name'] in HOSTS and seg['vm'] <= va < seg['vm'] + seg['vs']:
            return seg['name']
    raise ValueError(f'{va:#x} 不在任何 prelink host 里')


class _Index:
    """被剥除范围（互不重叠、升序）的向量化命中查询。"""

    def __init__(self, ranges):
        self.ranges = ranges
        self.lo = np.array([r[0] for r in ranges], dtype=np.uint64)
        self.hi = np.array([r[1] for r in ranges], dtype=np.uint64)
        if any(self.lo[1:] < self.hi[:-1]):
            raise ValueError('被剥除的段互相重叠')

    def hit(self, values):
        values = np.asarray(values, dtype=np.uint64)
        i = np.searchsorted(self.lo, values, side='right').astype(np.int64) - 1
        return (i >= 0) & (values < self.hi[np.maximum(i, 0)])

    def overlaps_page(self, pages):
        pages = np.asarray(pages, dtype=np.uint64)
        i = np.searchsorted(self.lo, pages + np.uint64(0xfff), side='right').astype(np.int64) - 1
        return (i >= 0) & (self.hi[np.maximum(i, 0)] > pages)

    def overlaps(self, lo, hi):
        i = int(np.searchsorted(self.lo, np.uint64(hi - 1), side='right')) - 1
        return i >= 0 and int(self.hi[i]) > lo

    def which(self, va):
        i = int(np.searchsorted(self.lo, np.uint64(va), side='right')) - 1
        return self.ranges[i][2] + '/' + self.ranges[i][3]


# ------------------------------------------------------------------ 引用扫描

def _targets(words, i0, rd, page):
    """adrp 之后在同一函数窗口内用该寄存器（及 mov/add 衍生）算出的地址。"""
    regs, out = {rd: page}, []
    for j in range(i0 + 1, min(i0 + 160, len(words))):
        y = int(words[j])
        if y == 0xd65f03c0 or (y & 0xfffffc1f) == 0xd61f0000:                              # ret / br：本函数结束
            break
        if (y >> 26) in (0b100101, 0b000101) or (y & 0xfffffc1f) == 0xd63f0000:            # bl / b / blr：只有 x19+ 活过去
            regs = {r: v for r, v in regs.items() if r > 18}
            if not regs:
                break
            continue
        n, d = (y >> 5) & 31, y & 31
        if (y & 0x1f000000) == 0x11000000 and n in regs and n != 31:        # add/sub imm
            v = (y >> 10) & 0xfff
            v <<= 12 if (y >> 22) & 1 else 0
            addr = (regs[n] + (-v if (y >> 30) & 1 else v)) & MASK
            out.append(addr)
            if (y >> 29) & 1 == 0 and d != 31:
                regs[d] = addr
            continue
        if (y & 0x3b000000) == 0x39000000 and n in regs:                    # ld/st unsigned imm
            size, vec, opc = (y >> 30) & 3, (y >> 26) & 1, (y >> 22) & 3
            scale = 4 if vec and size == 0 and opc & 2 else size
            out.append((regs[n] + (((y >> 10) & 0xfff) << scale)) & MASK)
            if not vec and (y >> 22) & 1:
                regs.pop(d, None)
            continue
        if (y & 0x3a000000) == 0x28000000 and n in regs:                    # ldp/stp
            imm = (y >> 15) & 0x7f
            imm -= 128 if imm >> 6 else 0
            scale = 2 + ((y >> 31) & 1) if not (y >> 26) & 1 else 2 + ((y >> 30) & 3)
            out.append((regs[n] + (imm << scale)) & MASK)
            continue
        if (y & 0x7fe0ffe0) == 0x2a0003e0:                                  # mov xd, xm
            m = (y >> 16) & 31
            if m in regs:
                regs[d] = regs[m]
            else:
                regs.pop(d, None)
            continue
        op0 = (y >> 25) & 15
        if d in regs and (op0 in (8, 9, 5, 13) or (op0 & 5) == 4 and (y >> 22) & 1):
            regs.pop(d)                                                      # 其余写 Rd 的指令：丢弃
        if not regs:
            break
    return out


def scan_refs(k, data, index):
    """保留区里指向被剥除范围的引用：8 字节指针、b/bl、adrp 配对。返回 dict(kind -> [(site, target, owner)])。"""
    out = {'pointer': [], 'branch': [], 'adrp': [], 'adrp_unresolved': 0, 'ignored_branch': []}
    owners = []
    for bundle in k.kexts:
        info = k.kexts[bundle]
        if '_PrelinkExecutableLoadAddr' in info and '_PrelinkInterfaceUUID' not in info:
            owners += [(s['vm'], s['vm'] + s['vs'], bundle) for s in k.ksegments(bundle) if s['vs']]
    owners.sort()
    ostart = [o[0] for o in owners]

    def owner_of(va):
        from bisect import bisect_right
        i = bisect_right(ostart, va) - 1
        return owners[i][2] if i >= 0 and va < owners[i][1] else 'kernel'

    def removed(va):
        return bool(index.hit([va])[0])

    mapped = [s for s in k.segs if s['fs']]
    values = np.frombuffer(data[:len(data) & ~7], dtype='<u8')
    for pos in np.nonzero(index.hit(values))[0]:
        off = int(pos) * 8
        va = next((s['vm'] + off - s['fo'] for s in mapped if s['fo'] <= off < s['fo'] + s['fs']), None)
        if va is not None and not removed(va):
            out['pointer'].append((va, int(values[pos]), index.which(int(values[pos]))))
    for seg in k.segs:
        if seg['name'] not in ('__TEXT_EXEC', '__PLK_TEXT_EXEC', '__KLD') or not seg['vs']:
            continue
        words = np.frombuffer(data[seg['fo']:seg['fo'] + (seg['fs'] & ~3)], dtype='<u4')
        pcs = np.uint64(seg['vm']) + np.uint64(4) * np.arange(len(words), dtype=np.uint64)
        idx = np.nonzero((words & 0x7c000000) == 0x14000000)[0]
        imm = words[idx].astype(np.int64) & 0x3ffffff
        imm = np.where(imm >> 25, imm - (1 << 26), imm)
        target = (pcs[idx].astype(np.int64) + imm * 4).astype(np.uint64)
        for j in np.nonzero(index.hit(target))[0]:
            site = int(pcs[idx[j]])
            if removed(site):
                continue
            row = (site, int(target[j]), index.which(int(target[j])))
            (out['ignored_branch'] if owner_of(site) in IGNORED_BRANCH_SOURCES else out['branch']).append(row)
        adrp = np.nonzero((words & 0x9f000000) == 0x90000000)[0]
        w = words[adrp].astype(np.int64)
        immv = (((w >> 5) & 0x7ffff) << 2) | ((w >> 29) & 3)
        immv = np.where(immv >> 20, immv - (1 << 21), immv)
        page = ((pcs[adrp] & np.uint64(~0xfff & MASK)).astype(np.int64) + (immv << 12)).astype(np.uint64)
        for j in np.nonzero(index.overlaps_page(page))[0]:
            site = int(pcs[adrp[j]])
            if removed(site):
                continue
            used = _targets(words, int(adrp[j]), int(words[adrp[j]]) & 31, int(page[j]))
            hits = [t for t in used if removed(t)]
            if not used:
                out['adrp_unresolved'] += 1
            for t in hits:
                out['adrp'].append((site, t, index.which(t)))
    return out


def _check_refs(refs):
    bad = {kind: rows[:8] for kind, rows in refs.items() if kind in ('pointer', 'branch', 'adrp') and rows}
    if bad:
        raise ValueError('保留区引用了被剥除的 kext: ' + json.dumps(bad, default=hex))


# ------------------------------------------------------------------ plist

def _kext_spans(xml):
    stack, spans, start = [], [], None
    for m in TAG.finditer(xml):
        closing, name, _, selfclose = m.groups()
        if closing:
            stack.pop()
            if name == b'dict' and stack == [b'dict', b'array'] and start is not None:
                spans.append((start, m.end()))
                start = None
        elif not selfclose:
            if name == b'dict' and stack == [b'dict', b'array']:
                start = m.start()
            stack.append(name)
    return spans


def _definitions(xml):
    defs = {}
    for m in TAG.finditer(xml):
        closing, name, attrs, selfclose = m.groups()
        a = ID_ATTR.search(attrs)
        if closing or selfclose or not a:
            continue
        end = xml.index(b'</' + name + b'>', m.end())
        if b'<' in xml[m.end():end]:
            raise ValueError('带 ID 的元素不是标量，无法搬运')
        defs[int(a.group(1))] = (name, xml[m.start():end + len(name) + 3])
    return defs


def rewrite_plist(k, removed):
    """删除 removed 的 kext 条目，保持 ID/IDREF 先定义后引用。返回新 XML（bytes）。"""
    xml = k.xml
    start = xml.find(b'<dict>')
    spans = _kext_spans(xml)
    order = [e['CFBundleIdentifier'] for e in k.info['_PrelinkInfoDictionary']]
    if len(spans) != len(order):
        raise ValueError(f'plist 条目数 {len(spans)} != 解码条目数 {len(order)}')
    defs = _definitions(xml)
    out, cursor = [], 0
    for (a, b), bundle in zip(spans, order):
        if bundle in removed:
            out.append(xml[cursor:a])
            cursor = b
    out.append(xml[cursor:])
    new = b''.join(out)
    seen, out, pos = set(), [], 0
    for m in TAG.finditer(new):
        closing, name, attrs, selfclose = m.groups()
        if closing or m.start() < pos:
            continue
        d, r = ID_ATTR.search(attrs), IDREF_ATTR.search(attrs)
        if d and not selfclose:
            n = int(d.group(1))
            if n in seen:                                   # 定义已搬到更早的引用处：本处改成引用
                end = new.index(b'</' + name + b'>', m.end()) + len(name) + 3
                out += [new[pos:m.start()], b'<' + name + b' IDREF="' + str(n).encode() + b'"/>']
                pos = end
            seen.add(n)
        elif r:
            n = int(r.group(1))
            if n not in seen:                               # 引用先于定义（定义原在被删区）：就地展开定义
                out += [new[pos:m.start()], defs[n][1]]
                pos = m.end()
                seen.add(n)
    out.append(new[pos:])
    return xml[:start] + b''.join(out)


def rewrite_slots(k, removed_index):
    base = next(s['vm'] for s in k.segs if s['name'] == '__PRELINK_TEXT')
    slots = k.slide_slots()
    keep = [va for va, hit in zip(slots, removed_index.hit(slots)) if not hit]
    blob = struct.pack('<I', len(keep)) + b''.join(struct.pack('<I', va - base) for va in keep)
    return blob, len(slots) - len(keep)


def patch_info(k, data, xml, blob):
    start = xml.index(KASLR_KEY) + len(KASLR_KEY)
    end = xml.index(b'</data>', start)
    xml = xml[:start] + base64.b64encode(blob) + xml[end:]
    info = next(s for s in k.segs if s['name'] == '__PRELINK_INFO')
    if len(xml) > info['fs']:
        raise ValueError('新 plist 比 __PRELINK_INFO 还大')
    data[info['fo']:info['fo'] + info['fs']] = xml + bytes(info['fs'] - len(xml))
    return len(xml), info['fs']


# ------------------------------------------------------------------ Mach-O 头桩 / 清零

def _stub(k, data, bundle):
    """__PRELINK_TEXT 里的头改成只剩 __TEXT（无 section）+ UUID + SPLIT_INFO，filesize 不变。返回 (addr, 桩长, filesize)。"""
    addr = k.kexts[bundle]['_PrelinkExecutableLoadAddr']
    off = k.offset(addr)
    cmds, text_fs = [], None
    for cmd, raw in k.commands(off):
        if cmd == 0x19:
            if raw[8:24].rstrip(b'\0') != b'__TEXT':
                continue
            text_fs = struct.unpack_from('<Q', raw, 48)[0]
            raw = bytearray(raw[:72])
            struct.pack_into('<II', raw, 0, 0x19, 72)
            struct.pack_into('<I', raw, 64, 0)
            raw = bytes(raw)
        elif cmd not in (0x1b, 0x1e):                      # 只留 UUID 与 SPLIT_INFO
            continue
        cmds.append((cmd, raw))
    if not text_fs or 0x1e not in {c for c, _ in cmds}:
        raise ValueError(f'{bundle}: 头缺 __TEXT 或 LC_SEGMENT_SPLIT_INFO')
    body = b''.join(raw for _, raw in cmds)
    head = bytearray(data[off:off + 32])
    struct.pack_into('<II', head, 16, len(cmds), len(body))
    return off, bytes(head) + body, text_fs


def strip_data(k, data, bundles):
    holes, freed = [], {h: 0 for h in HOSTS}
    prelink = next(s for s in k.segs if s['name'] == '__PRELINK_TEXT')
    stubs = {}
    for bundle in bundles:
        addr = k.kexts[bundle]['_PrelinkExecutableLoadAddr']
        if prelink['vm'] <= addr < prelink['vm'] + prelink['vs']:
            stubs[bundle] = _stub(k, data, bundle)
    for bundle in bundles:
        for seg in k.ksegments(bundle):
            if not seg['vs'] or seg['name'] == '__LINKEDIT':
                continue
            lo = k.offset(seg['vm'])
            data[lo:lo + seg['vs']] = bytes(seg['vs'])
            freed[_host(k, seg['vm'])] += seg['vs']
        if bundle in stubs:
            off, head, fs = stubs[bundle]
            data[off:off + len(head)] = head
            stub_end = (len(head) + 15) & ~15
            holes.append(dict(bundle=bundle, header=prelink['vm'] + off - prelink['fo'], stub=len(head),
                              text_filesize=fs, free_after_stub=((fs + 63) & ~63) - stub_end))
            freed['__PRELINK_TEXT'] -= len(head)
    return holes, freed


# ------------------------------------------------------------------ 验证

def verify(src, out_path, bundles, index, before_refs=None):
    from patches.n56.shared.impl.kc.j96.kext_layout import verify_header_chain
    new = Kernel(out_path)
    if set(new.kexts) != set(src.kexts) - set(bundles):
        raise ValueError('输出的 kext 集合不对')
    for bundle, info in new.kexts.items():
        if info != src.kexts[bundle]:
            raise ValueError(f'{bundle}: plist 条目在改写后与原版不一致')
    slots = new.slide_slots()
    if len(slots) != len(src.slide_slots()) - sum(1 for va in src.slide_slots() if index.hit([va])[0]):
        raise ValueError('KASLR 槽数不一致')
    if index.hit(slots).any():
        raise ValueError('仍有 KASLR 槽落在被剥除范围内')
    chain = verify_header_chain(new)
    # 保留 kext 的段与原版逐字节一致；变化只允许出现在被剥除范围与 __PRELINK_INFO 内
    a, b = np.frombuffer(src.data, dtype=np.uint8), np.frombuffer(new.data, dtype=np.uint8)
    if len(a) != len(b):
        raise ValueError('输出长度变了')
    diff = np.nonzero(a != b)[0]
    allowed = [(s['fo'], s['fo'] + s['fs']) for s in src.segs if s['name'] == '__PRELINK_INFO']
    for lo, hi, _, _ in index.ranges:
        allowed.append((src.offset(lo), src.offset(lo) + (hi - lo)))
    allowed.sort()
    starts = np.array([x[0] for x in allowed])
    ends = np.array([x[1] for x in allowed])
    pos = np.searchsorted(starts, diff, side='right') - 1
    outside = diff[(pos < 0) | (diff >= ends[np.maximum(pos, 0)])]
    if len(outside):
        raise ValueError(f'有 {len(outside)} 字节在允许范围外被改动，首个偏移 {int(outside[0]):#x}')
    refs = scan_refs(new, new.data, index)
    _check_refs(refs)
    return dict(kexts=len(new.kexts), slots=len(slots), chain_headers=len(chain),
                changed_bytes=len(diff), info_used=len(new.xml))


def _capacity(path):
    from .transplant.core import KC, capacity
    return capacity(KC(path))


def _jsonable(rows):
    out = {}
    for name, row in rows.items():
        row = dict(row)
        if 'largest' in row:
            row['largest'] = [(hex(a), hex(n)) for a, n in row['largest']]
        if 'address' in row:
            row['address'] = hex(row['address'])
        out[name] = row
    return out


def build(input_path, output_dir, optional=True):
    input_path, output_dir = Path(input_path), Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    k = Kernel(input_path)
    chosen = select(k, optional)
    ranges = _ranges(k, chosen)
    index = _Index(ranges)
    for lo, hi, owner in k.claims():
        if owner.split('/')[0] not in chosen and index.overlaps(lo, hi):
            raise ValueError(f'{owner} 与被剥除范围相交')
    refs = scan_refs(k, k.data, index)
    _check_refs(refs)

    data = bytearray(k.data)
    blob, dropped = rewrite_slots(k, index)
    xml = rewrite_plist(k, set(chosen))
    used, cap = patch_info(k, data, xml, blob)
    holes, freed = strip_data(k, data, chosen)
    out = output_dir / 'kernel.strip_tv.raw'
    out.write_bytes(data)
    check = verify(k, out, chosen, index)
    report = dict(
        output_kernel=str(out), removed={b: chosen[b] for b in chosen},
        freed_by_host={h: n for h, n in freed.items()}, freed_total=sum(freed.values()),
        slots_dropped=dropped, plist=dict(before=len(k.xml), after=used, capacity=cap),
        chain_holes=holes, verify=check,
        refs=dict(adrp_unresolved=refs['adrp_unresolved'], ignored_branch=[(hex(s), hex(t), o) for s, t, o in refs['ignored_branch']]),
        capacity_before=_jsonable(_capacity(input_path)), capacity_after=_jsonable(_capacity(out)))
    (output_dir / 'strip_tv.json').write_text(json.dumps(report, indent=1, default=hex))
    return report


if __name__ == '__main__':
    import sys
    rep = build(sys.argv[1], sys.argv[2], optional='--no-optional' not in sys.argv)
    print(json.dumps({k: v for k, v in rep.items() if k not in ('capacity_before', 'capacity_after', 'chain_holes')},
                     indent=1, default=hex))
