"""给 KC 的 kext 区扩容：__PLK_TEXT_EXEC（代码）、__PRELINK_TEXT（kext 头+只读数据）、__PRELINK_DATA、__PRELINK_INFO。

tvOS KC 是按自己的 kext 集合紧凑打包的，补 iPhone 驱动后代码区只剩零碎空隙；音频（CS42L67/CS35L19 及其
MikeyBus 依赖 CS42L75、IOMikeyBusFamily 等）放不下。

布局（VA 升序）：__PRELINK_TEXT | __PLK_TEXT_EXEC | __PLK_DATA_CONST | 内核 __TEXT ... | __PRELINK_DATA | __PRELINK_INFO
文件顺序：内核各段 | __PRELINK_TEXT | __PLK_TEXT_EXEC | __PLK_DATA_CONST | __PRELINK_DATA | __PRELINK_INFO（文件末尾）

做法：
- __PRELINK_TEXT 整体下移 N = E + P，段长 +P；__PLK_TEXT_EXEC 起点下移 E、段长 +E。代码本身一字不动，
  只有 __PRELINK_TEXT 的内容换了地址。文件里在 __PLK_TEXT_EXEC 之前插入 N 个零字节（前 P 归 __PRELINK_TEXT，后 E 归代码段）。
- __PRELINK_INFO（最高段，内核只按段头找它）上移 D，__PRELINK_DATA 段长 +D；__PRELINK_INFO 段长 +I。
iBoot（12 n56 iBEC 0x83000e738）取所有段（除 __PAGEZERO）最小 vmaddr 向下 2MB 对齐作虚拟基址；
__PRELINK_TEXT 原起点到 2MB 对齐基址之间本有余量，N 不超过它则基址与物理布局都不变。
allow_base_move：允许越过（J81 iBEC 0x11948–0x1196c 同样取最小 vmaddr 向下 2MB 对齐作基址、各段按与基址的
差放物理内存，越过只是基址再低一档、整体物理平移；镜像上限 0x1e000000）。

指向 __PRELINK_TEXT 的引用（第 39 轮后实测全量扫描）：
- kext 代码和补丁放在空隙里的代码的 adrp（页偏移 −N/4K，配对 add/ldr 的页内偏移不变）；kext 代码段外没有；内核本体没有；
  adr / 字面量 ldr 没有；b/bl 只有混淆死分支和代码区里的数据块（不动）。
- KASLR 表登记的指针（值 −N）；_PrelinkLinkKASLROffsets 以 __PRELINK_TEXT 起点为基准，基准下移 N，偏移全部 +N。
- 各 kext Mach-O 头里落在 __PRELINK_TEXT 的段/节地址（−N）；plist 里落在 __PRELINK_TEXT 的整数（头地址，−N）。
- KC 主头的段命令与文件偏移按新布局重写。内核本体 36560 条 locrel 没有指向 __PRELINK_TEXT 的。
头链（xnu kalloc_type_view_parse 按 align64(__TEXT.filesize) 逐个走）末尾的桩头 filesize 延到新段尾，
header_slots（epitaxy/classes/transplant.py） 会把它当可切分的大槽用。
"""
import base64
import hashlib
import hmac
import json
import re
import struct
from pathlib import Path

import numpy as np

from patches.lib.kernel.kext_layout import LC_SEGMENT_SPLIT_INFO, prelink_text_chain
from patches.lib.kernel.image import Kernel, qwords

E_ = 0x100000         # __PLK_TEXT_EXEC 增量
P_ = 0x60000          # __PRELINK_TEXT 增量
D_ = 0x80000          # __PRELINK_DATA 增量
I_ = 0x80000          # __PRELINK_INFO 增量
PAGE = 0x4000
MASK64 = (1 << 64) - 1
KASLR_KEY = b'<key>_PrelinkLinkKASLROffsets</key><data>'
INTEGER = re.compile(rb'(<integer[^>]*>)(0x[0-9a-fA-F]+|[0-9]+)(</integer>)')   # 原生十六进制，搬进来的写十进制


def _segments(data):
    """[(cmd 文件偏移, 名字, vm, vs, fo, fs, nsect)]"""
    n, size = struct.unpack_from('<II', data, 16)
    p, out = 32, []
    for _ in range(n):
        cmd, length = struct.unpack_from('<II', data, p)
        if cmd == 0x19:
            name = data[p + 8:p + 24].rstrip(b'\0').decode()
            vm, vs, fo, fs = struct.unpack_from('<QQQQ', data, p + 24)
            out.append((p, name, vm, vs, fo, fs, struct.unpack_from('<I', data, p + 64)[0]))
        p += length
    return out


def _owned_code(k):
    """kext 代码段（含切段）的 VA 区间。"""
    out = []
    for bundle, info in k.kexts.items():
        if '_PrelinkExecutableLoadAddr' in info and '_PrelinkInterfaceUUID' not in info:
            out += [(s['vm'], s['vm'] + s['vs']) for s in k.ksegments(bundle) if s['name'] == '__TEXT_EXEC' and s['vs']]
    return sorted(out)


def _gaps(owned, segment):
    """kext 代码之间的空隙：前面的步骤把新代码放在这里。"""
    at, out = segment['vm'], []
    for start, end in [*owned, (segment['vm'] + segment['vs'],) * 2]:
        if start > at:
            out.append((at, start))
        at = max(at, end)
    return out


def _adrp_targets(words, pc0):
    """(adrp 掩码, 页目标) —— 用相对 pc0 的 int64 运算避免溢出，返回相对 pc0 的页地址。"""
    w = words.astype(np.int64)
    imm = (((w >> 5) & 0x7ffff) << 2) | ((w >> 29) & 3)
    imm = np.where(imm >= (1 << 20), imm - (1 << 21), imm)
    rel = 4 * np.arange(len(w), dtype=np.int64)
    page = ((rel + (pc0 & 0xfff)) & ~0xfff) - (pc0 & 0xfff) + (imm << 12)   # 相对 pc0
    return (w & 0x9f000000) == 0x90000000, page


def build(input_path, output_dir, skip_stub=False, sizes=None, allow_base_move=False):
    """sizes=(E, P, D, I)：不给用本模块默认值（N56）。"""
    E, P, D, I = sizes or (E_, P_, D_, I_)
    N = E + P
    work = Path(output_dir)
    work.mkdir(parents=True, exist_ok=True)
    k = Kernel(input_path)
    data = k.data
    segs = {s[1]: s for s in _segments(data)}
    _, _, pt_vm, pt_vs, pt_fo, pt_fs, _ = segs['__PRELINK_TEXT']
    _, _, te_vm, te_vs, te_fo, te_fs, _ = segs['__PLK_TEXT_EXEC']
    _, _, pd_vm, pd_vs, pd_fo, pd_fs, _ = segs['__PRELINK_DATA']
    _, _, pi_vm, pi_vs, pi_fo, pi_fs, _ = segs['__PRELINK_INFO']
    lo, hi = pt_vm, pt_vm + pt_vs
    lowest = min(s[2] for s in segs.values() if s[3] and s[1] != '__PAGEZERO')
    highest = max(s[2] + s[3] for s in segs.values() if s[3])
    checks = {
        '__PRELINK_TEXT 是最低段': lowest == pt_vm,
        'N 不越过 iBoot 的 2MB 对齐基址': allow_base_move or pt_vm - N >= (pt_vm & ~0x1fffff),
        '__PRELINK_TEXT 与 __PLK_TEXT_EXEC 首尾相接（VA/文件）': hi == te_vm and pt_fo + pt_fs == te_fo,
        '段整段落盘': pt_vs == pt_fs and te_vs == te_fs and pd_vs == pd_fs and pi_vs == pi_fs,
        '__PRELINK_DATA 与 __PRELINK_INFO 首尾相接（VA/文件）': pd_vm + pd_vs == pi_vm and pd_fo + pd_fs == pi_fo,
        '__PRELINK_INFO 是最高段且在文件末尾': pi_vm + pi_vs == highest and pi_fo + pi_fs == len(data),
        '增量按 16K 对齐': not (E % PAGE or P % PAGE or D % PAGE or I % PAGE),
    }
    bad = [name for name, ok in checks.items() if not ok]
    if bad:
        raise ValueError(f'kc_expand 前提不成立: {bad}')

    # ---- 1. 文件：__PLK_TEXT_EXEC 前插 N，__PRELINK_INFO 前插 D，末尾补 I
    out = bytearray(data[:te_fo]) + bytes(N) + data[te_fo:pi_fo] + bytes(D) + data[pi_fo:] + bytes(I)

    def new_fo(fo):
        return fo + (N if fo >= te_fo else 0) + (D if fo >= pi_fo else 0)

    # ---- 2. KC 主头的段命令
    for p, name, vm, vs, fo, fs, nsect in _segments(out):
        nvm, nvs, nfo, nfs = vm, vs, fo, fs
        if name == '__PRELINK_TEXT':
            nvm, nvs, nfs = vm - N, vs + P, fs + P
        elif name == '__PLK_TEXT_EXEC':
            nvm, nvs, nfs, nfo = vm - E, vs + E, fs + E, fo + P
        elif fs or fo:
            nfo = new_fo(fo) if fo >= te_fo else fo
        if name == '__PRELINK_DATA':
            nvs, nfs = vs + D, fs + D
        if vm >= pi_vm and name in ('__PRELINK_INFO', '__PLK_LLVM_COV', '__PLK_LINKEDIT'):
            nvm = vm + D
            if name == '__PRELINK_INFO':
                nvs, nfs = vs + I, fs + I
        struct.pack_into('<QQQQ', out, p + 24, nvm, nvs, nfo, nfs)
        for i in range(nsect):
            sp = p + 72 + 80 * i
            addr, size = struct.unpack_from('<QQ', out, sp + 32)
            offset = struct.unpack_from('<I', out, sp + 48)[0]
            whole = addr == vm and size == vs
            if name in ('__PRELINK_TEXT', '__PLK_TEXT_EXEC', '__PRELINK_DATA', '__PRELINK_INFO') and size and not whole:
                raise ValueError(f'{name} 的节不覆盖整段，不能按整段扩')
            addr += nvm - vm
            if whole:
                size = nvs
            if offset:
                offset = offset - fo + nfo
            struct.pack_into('<QQ', out, sp + 32, addr, size)
            struct.pack_into('<I', out, sp + 48, offset)

    tmp = work / 'kc.expand.stage.raw'
    tmp.write_bytes(out)
    new = Kernel(tmp)

    report = dict(N=hex(N), E=hex(E), P=hex(P), D=hex(D), I=hex(I))

    # ---- 3. kext 头（已随 __PRELINK_TEXT 下移）里落在旧 __PRELINK_TEXT 的段/节地址
    # 文件偏移字段两种写法：原生 kext = 相对本头（vm − 头地址），搬进来的 = KC 文件偏移。
    # corecrypto 的 FIPS 自检按 头 + 节 offset 找 __text（第 42 轮 -2074），所以两种都要按新布局重算。
    heads, _ = prelink_text_chain(k)
    header_edits = offset_edits = 0

    def moved(va):
        return va - N if lo <= va < hi else va

    def new_offset(value, va, head):
        if not value:
            return value
        if value == (va - head) & MASK64:
            return (moved(va) - (head - N)) & MASK64
        try:
            if value == k.offset(va):
                return new.offset(moved(va))
        except ValueError:
            pass
        return value                                   # 桩头的 __LINKEDIT（vm 0, fileoff 0x1000）等

    for h in heads:
        head = h['address']
        base = new.offset(head - N)
        ncmds = struct.unpack_from('<I', out, base + 16)[0]
        p = base + 32
        for _ in range(ncmds):
            cmd, length = struct.unpack_from('<II', out, p)
            if cmd == 0x19:
                vm, vs, fo = struct.unpack_from('<QQQ', out, p + 24)
                if vs:
                    nfo = new_offset(fo, vm, head)
                    if nfo != fo:
                        struct.pack_into('<Q', out, p + 40, nfo)
                        offset_edits += 1
                if lo <= vm < hi:
                    struct.pack_into('<Q', out, p + 24, vm - N)
                    header_edits += 1
                for i in range(struct.unpack_from('<I', out, p + 64)[0]):
                    sp = p + 72 + 80 * i
                    addr, size = struct.unpack_from('<QQ', out, sp + 32)
                    offset = struct.unpack_from('<I', out, sp + 48)[0]
                    if size:
                        noff = new_offset(offset, addr, head)
                        if noff != offset:
                            if noff >> 32:
                                raise ValueError(f'{head:#x} 节偏移超 32 位')
                            struct.pack_into('<I', out, sp + 48, noff)
                            offset_edits += 1
                    if lo <= addr < hi:
                        struct.pack_into('<Q', out, sp + 32, addr - N)
                        header_edits += 1
            p += length
    report['header_edits'] = header_edits
    report['offset_edits'] = offset_edits

    # ---- 4. kext 代码里指向 __PRELINK_TEXT 的 adrp
    owned = _owned_code(k)
    gaps = _gaps(owned, next(s for s in k.segs if s['name'] == '__PLK_TEXT_EXEC'))
    adrp_edits = 0
    for start, end in owned + gaps:
        fo = new.offset(start, end - start)
        words = np.frombuffer(bytes(out[fo:fo + end - start]), dtype='<u4').copy()
        is_adrp, page = _adrp_targets(words, start)
        hit = is_adrp & (page >= lo - start) & (page < hi - start)
        if (start, end) in gaps:                    # 空隙里还有数据：下一条用到同一个寄存器才算代码
            hit[:-1] &= (words[1:] >> 5 & 31) == (words[:-1] & 31)
        at = np.nonzero(hit)[0]
        if len(at):
            word = words[at].astype(np.int64)
            pages = ((word >> 29 & 3 | (word >> 5 & 0x7ffff) << 2) ^ 1 << 20) - (1 << 20) - (N >> 12)            # N 是整页：adrp 的页数减去 N 的页数
            if (pages < -(1 << 20)).any():
                raise ValueError(f'{start:#x} 起的代码里有 adrp 够不到下移后的 __PRELINK_TEXT')
            words[at] = word & 0x9f00001f | (pages & 3) << 29 | (pages >> 2 & 0x7ffff) << 5
            out[fo:fo + end - start] = words.tobytes()
        adrp_edits += len(at)
    report['adrp_edits'] = adrp_edits

    # ---- 5. KASLR 指针值与偏移表
    slots = np.array(k.slide_slots(), np.uint64)
    if ((slots >= np.uint64(lo)) & (slots < np.uint64(hi))).any():
        raise ValueError('有 KASLR 槽落在 __PRELINK_TEXT 内（偏移规则要分开处理）')
    values = qwords(new, slots, out)
    inside = (values >= np.uint64(lo)) & (values < np.uint64(hi))
    for s, v in zip(slots[inside].tolist(), values[inside].tolist()):
        struct.pack_into('<Q', out, new.offset(s, 8), v - N)
    pointer_edits = int(inside.sum())
    report['pointer_edits'] = pointer_edits

    # ---- 5b. kmod_info.address（+0x9c，kext 头地址）：不在 KASLR 表里（内核自己加 slide），单独改。
    # 第 40 轮：漏了这项，OSKext 按旧地址遍历头里的 load command，读进字符串区 data abort。
    # 全 KC 扫过（4 字节对齐），指向 __PRELINK_TEXT 的非槽值只有这 153 个、kext 头 475 处、内核主头 2 处。
    kmod_edits = 0
    for info in k.kexts.values():
        kmod = info.get('_PrelinkKmodInfo')
        if not kmod:
            continue
        off = new.offset(kmod + 0x9c, 8)
        v = struct.unpack_from('<Q', out, off)[0]
        if lo <= v < hi:
            struct.pack_into('<Q', out, off, v - N)
            kmod_edits += 1
    report['kmod_edits'] = kmod_edits

    pi_new = next(s for s in new.segs if s['name'] == '__PRELINK_INFO')
    xml = bytes(out[pi_new['fo']:pi_new['fo'] + pi_new['fs']])
    start = xml.index(KASLR_KEY) + len(KASLR_KEY)
    stop = xml.index(b'</data>', start)
    blob = base64.b64decode(xml[start:stop])
    words = np.frombuffer(blob, '<u4').astype(np.int64)
    if words[0] != len(words) - 1:
        raise ValueError('KASLR 计数不符')
    words[1:] += N
    if words[1:].max() >= 1 << 32:
        raise ValueError('KASLR 偏移溢出 32 位')
    encoded = base64.b64encode(words.astype('<u4').tobytes())
    if len(encoded) != stop - start:
        raise ValueError('KASLR 表重编码长度变了')
    xml = xml[:start] + encoded + xml[stop:]

    # ---- 6. plist 里落在 __PRELINK_TEXT 的整数（各 kext 头地址），等长替换
    integer_edits = 0

    def fix(m):
        nonlocal integer_edits
        text = m.group(2)
        v = int(text, 16) if text.startswith(b'0x') else int(text)
        if lo <= v < hi:
            integer_edits += 1
            return m.group(1) + (b'0x%x' if text.startswith(b'0x') else b'%d') % (v - N) + m.group(3)
        return m.group(0)
    fixed = INTEGER.sub(fix, xml)
    if len(fixed) != len(xml):
        raise ValueError('plist 整数替换改变了长度')
    out[pi_new['fo']:pi_new['fo'] + pi_new['fs']] = fixed
    report['integer_edits'] = integer_edits

    # ---- 7. 头链末尾的桩（不在 plist 里的头）把 __TEXT 延到新段尾，没有就补一个
    # skip_stub=True 时跳过（用于在原始 stock KC 上做纯尺寸对齐扩容，不需要头链走到新段尾）
    new_end = lo - N + pt_vs + P
    last = heads[-1]
    listed = {i['_PrelinkExecutableLoadAddr'] for i in k.kexts.values() if '_PrelinkExecutableLoadAddr' in i}
    if not skip_stub:
        stub = last['address'] - N
        if last['address'] in listed:                                              # 没剥过的内核末尾是真 kext：在它后面接一个桩头
            stub += last['step']
            struct.pack_into('<32s2I16s4Q4I2I8x', out, new.offset(stub), out[new.offset(last['address'] - N):][:32],
                             0x19, 72, b'__TEXT', stub, 0, 0, 0, 1, 1, 0, 0, LC_SEGMENT_SPLIT_INFO, 16)
            struct.pack_into('<2I', out, new.offset(stub) + 16, 2, 88)
        off = new.offset(stub)
        ncmds = struct.unpack_from('<I', out, off + 16)[0]
        p = off + 32
        for _ in range(ncmds):
            cmd, length = struct.unpack_from('<II', out, p)
            if cmd == 0x19 and out[p + 8:p + 14] == b'__TEXT':
                struct.pack_into('<QQ', out, p + 24, stub, new_end - stub)      # vmaddr, vmsize
                struct.pack_into('<Q', out, p + 48, new_end - stub)            # filesize
                break
            p += length
        else:
            raise ValueError('桩头没有 __TEXT 段命令')
        body = (32 + struct.unpack_from('<I', out, off + 20)[0] + 15) & ~15
        if any(out[off + body:new.offset(new_end - 1) + 1]):
            raise ValueError('桩头之后到新段尾不是全零')
        report['stub'] = dict(address=hex(stub), size=hex(new_end - stub))
    else:
        report['stub'] = None

    # ---- 8. FIPS 完整性：corecrypto 开机自检用零密钥 HMAC-SHA256(__TEXT_EXEC,__text) 比 __TEXT,__fips_hmacs，
    # 不符就 panic "FIPS Kernel POST Failed (-2074)"（第 41 轮）。第 4 步改了它代码里的 adrp，这里按新字节重算。
    # 先在原 KC 上核对公式（存的值 == 旧字节的 HMAC），对不上就拒绝。
    report['fips'] = _refresh_fips(k, None, out, tmp)

    result = work / 'kc.expand.raw'
    result.write_bytes(out)
    tmp.unlink()
    report['verify'] = verify(k, Kernel(result), owned + gaps, skip_stub=skip_stub, sizes=(E, P, D, I))
    report['output_kernel'] = str(result)
    (work / 'kc-expand.json').write_text(json.dumps(report, indent=2, default=str) + '\n')
    return report


def _fips_sections(k, bundle):
    secs = {(seg['name'], x['name']): x for seg in k.ksegments(bundle) for x in seg['sections']}
    return secs.get(('__TEXT', '__fips_hmacs')), secs.get(('__TEXT_EXEC', '__text'))


def _refresh_fips(old, _unused, out, tmp):
    tmp.write_bytes(out)
    new = Kernel(tmp)
    edits = []
    for bundle, info in old.kexts.items():
        if '_PrelinkExecutableLoadAddr' not in info or '_PrelinkInterfaceUUID' in info:
            continue
        mac, text = _fips_sections(old, bundle)
        if mac is None:
            continue
        if mac['size'] != 32 or text is None:
            raise ValueError(f'{bundle}: __fips_hmacs 格式不认识')
        stored = old.read(mac['addr'], 32)
        if hmac.new(b'', old.read(text['addr'], text['size']), hashlib.sha256).digest() != stored:
            raise ValueError(f'{bundle}: 原 KC 上 FIPS HMAC 公式对不上，不能重算')
        nmac, ntext = _fips_sections(new, bundle)
        digest = hmac.new(b'', new.read(ntext['addr'], ntext['size']), hashlib.sha256).digest()
        off = new.offset(nmac['addr'], 32)
        out[off:off + 32] = digest
        edits.append(dict(bundle=bundle, hmac=nmac['addr'], old=stored.hex(), new=digest.hex()))
    return edits


def verify(old, new, owned, skip_stub=False, sizes=None):
    """独立复核：段内容、头链、plist 地址、KASLR 指针与 adrp 目标都等于旧值的映射。"""
    E, P, D, I = sizes or (E_, P_, D_, I_)
    N = E + P
    so = {s['name']: s for s in old.segs}
    sn = {s['name']: s for s in new.segs}
    lo, hi = so['__PRELINK_TEXT']['vm'], so['__PRELINK_TEXT']['vm'] + so['__PRELINK_TEXT']['vs']

    def moved(va):
        return va - N if lo <= va < hi else va
    # 1. 除 __PRELINK_TEXT 外各段内容按 VA 原样（代码/数据字节只允许 adrp 与 KASLR 指针处不同，下面逐项核）
    for name in ('__TEXT', '__DATA_CONST', '__TEXT_EXEC', '__DATA', '__PLK_DATA_CONST', '__PRELINK_DATA', '__LINKEDIT'):
        a, b = so[name], sn[name]
        if a['vm'] != b['vm'] or (name not in ('__PRELINK_DATA',) and a['vs'] != b['vs']):
            raise ValueError(f'{name} 位置变了')
    if sn['__PLK_TEXT_EXEC']['vm'] + E != so['__PLK_TEXT_EXEC']['vm']:
        raise ValueError('__PLK_TEXT_EXEC 起点不对')
    # 2. 头链：数量 = 旧数量，地址整体 −N，最后一个桩延到段尾
    ho, _ = prelink_text_chain(old)
    hn, tail = prelink_text_chain(new)
    if [h['address'] - N for h in ho] != [h['address'] for h in hn[:len(ho)]] or len(hn) > len(ho) + (not skip_stub):
        raise ValueError('头链地址不是整体 −N')
    if not skip_stub and tail != sn['__PRELINK_TEXT']['vm'] + sn['__PRELINK_TEXT']['vs']:
        raise ValueError(f'头链没走到新段尾: {tail:#x}')
    # 2b. 头里的文件偏移：每个非零字段在新 KC 里仍按原来的写法（相对头 / KC 文件偏移）指向同一处
    def kinds(k, head):
        out = []
        ncmds = struct.unpack('<I', k.read(head + 16, 4))[0]
        p = head + 32
        for _ in range(ncmds):
            cmd, length = struct.unpack('<II', k.read(p, 8))
            if cmd == 0x19:
                vm, vs, fo = struct.unpack('<QQQ', k.read(p + 24, 24))
                fields = [(vm, vs, fo)]
                for i in range(struct.unpack('<I', k.read(p + 64, 4))[0]):
                    sp = p + 72 + 80 * i
                    a, size = struct.unpack('<QQ', k.read(sp + 32, 16))
                    fields.append((a, size, struct.unpack('<I', k.read(sp + 48, 4))[0]))
                for va, size, value in fields:
                    if not size or not value:
                        out.append('zero')
                    elif value == (va - head) & MASK64:
                        out.append('rel')
                    else:
                        try:
                            out.append('abs' if value == k.offset(va) else 'other')
                        except ValueError:
                            out.append('other')
            p += length
        return out
    for a, b in zip(ho, hn):
        if kinds(old, a['address']) != kinds(new, b['address']):
            raise ValueError(f'头 {b["address"]:#x} 的文件偏移字段写法变了（没跟着重算）')
    # 3. plist：每个 kext 的加载地址 = 映射；__TEXT 段命令与之一致
    if set(old.kexts) != set(new.kexts):
        raise ValueError('kext 集合变了')
    for bundle, info in old.kexts.items():
        for key in ('_PrelinkExecutableLoadAddr', '_PrelinkExecutableSourceAddr', '_PrelinkKmodInfo'):
            if key in info and new.kexts[bundle][key] != moved(info[key]):
                raise ValueError(f'{bundle} {key} 不是映射值')
        if '_PrelinkExecutableLoadAddr' in info and '_PrelinkInterfaceUUID' not in info:
            for a, b in zip(old.ksegments(bundle), new.ksegments(bundle)):
                if b['vm'] != moved(a['vm']) or b['vs'] != a['vs']:
                    raise ValueError(f'{bundle} {a["name"]} 段地址不是映射值')
    # 4. KASLR：槽地址不变，值 = 映射
    s_old, s_new = old.slide_slots(), new.slide_slots()
    if s_old != s_new:
        raise ValueError('KASLR 槽地址变了')
    index = np.array(s_old, np.uint64)
    before, after = (qwords(k, index) for k in (old, new))
    inside = (before >= np.uint64(lo)) & (before < np.uint64(hi))
    for s in index[after != np.where(inside, before - np.uint64(N), before)].tolist():        # 数组先筛，剩下的逐个核
        if struct.unpack('<Q', new.read(s, 8))[0] != moved(struct.unpack('<Q', old.read(s, 8))[0]):
            raise ValueError(f'KASLR 槽 {s:#x} 值不是映射')
    # 5. kext 代码：逐字比较，只允许 adrp 不同且新页 = 映射(旧页)
    changed = 0
    for start, end in owned:
        a = np.frombuffer(old.read(start, end - start), dtype='<u4')
        b = np.frombuffer(new.read(start, end - start), dtype='<u4')
        diff = np.nonzero(a != b)[0]
        if not len(diff):
            continue
        ia, pa = (x[diff] for x in _adrp_targets(a, start))
        ib, pb = (x[diff] for x in _adrp_targets(b, start))
        for wrong, why in ((~(ia & ib) | ((a[diff] ^ b[diff]) & 0x9f00001f != 0), '非 adrp 指令被改'),
                           ((pb != pa - N) | (pa < lo - start) | (pa >= hi - start), 'adrp 新页不是映射')):
            if wrong.any():
                raise ValueError(f'{start + 4 * int(diff[wrong][0]):#x} {why}')
        changed += len(diff)
    # 6. 全量逐字节：除上面核过的 adrp / KASLR 指针 / kext 头加载命令 / 桩头外，各段字节与原来相同
    slots = np.sort(index)
    kmod_fields = set()
    for bundle, info in new.kexts.items():                 # kmod_info.address = 头地址（OSKext 按它遍历 load command）
        kmod = info.get('_PrelinkKmodInfo')
        if not kmod:
            continue
        address = struct.unpack('<Q', new.read(kmod + 0x9c, 8))[0]
        if address != info['_PrelinkExecutableLoadAddr']:
            raise ValueError(f'{bundle} kmod_info.address {address:#x} != 头 {info["_PrelinkExecutableLoadAddr"]:#x}')
        kmod_fields |= {kmod + 0x9c + i for i in range(8)}
    for name in ('__PLK_DATA_CONST', '__PRELINK_DATA', '__PLK_TEXT_EXEC'):
        a = np.frombuffer(old.read(so[name]['vm'], so[name]['vs']), dtype=np.uint8)
        b = np.frombuffer(new.read(so[name]['vm'], so[name]['vs']), dtype=np.uint8)
        diff = np.nonzero(a != b)[0]
        if name == '__PLK_TEXT_EXEC':
            words = diff & ~3
            words = words[np.append(True, words[1:] != words[:-1])] if len(words) else words
            free = np.ones(len(words), bool)
            for s, e in owned:
                free[np.searchsorted(words, s - so[name]['vm']):np.searchsorted(words, e - so[name]['vm'])] = False
            bad = [so[name]['vm'] + w for w in words[free].tolist()]
        else:
            # KASLR 槽不一定 8 字节对齐（J81 com.apple.nke.ppp 的 __data 有 4 字节对齐的指针），按槽覆盖的字节放行
            at = np.uint64(so[name]['vm']) + diff.astype(np.uint64)
            near = np.searchsorted(slots, at, side='right')                                      # 每个改动前面最近的槽；没有的算不在槽里
            inside = (near > 0) & (at - slots[np.maximum(near, 1) - 1] < 8) if len(slots) else np.zeros(len(at), bool)
            bad = [a for a in at[~inside].tolist() if a not in kmod_fields]
        if bad:
            raise ValueError(f'{name} 有未登记的改动，首个 {min(bad):#x}')
    pt_old = np.frombuffer(old.read(lo, hi - lo), dtype=np.uint8)
    pt_new = np.frombuffer(new.read(lo - N, hi - lo), dtype=np.uint8)
    allowed = []
    for h in hn:
        at = h['address'] + N - lo
        allowed.append((at, at + 32 + struct.unpack('<I', new.read(h['address'] + 20, 4))[0]))
    for bundle in old.kexts:                               # FIPS HMAC：必须等于新 __text 的 HMAC
        mac, text = (_fips_sections(new, bundle) if '_PrelinkExecutableLoadAddr' in old.kexts[bundle]
                     and '_PrelinkInterfaceUUID' not in old.kexts[bundle] else (None, None))
        if mac is None:
            continue
        if new.read(mac['addr'], 32) != hmac.new(b'', new.read(text['addr'], text['size']), hashlib.sha256).digest():
            raise ValueError(f'{bundle} FIPS HMAC 与新代码不符')
        allowed.append((mac['addr'] + N - lo, mac['addr'] + N - lo + 32))
    changed_text = pt_old != pt_new
    for a, b in allowed:
        changed_text[max(a, 0):max(b, 0)] = False
    bad = np.nonzero(changed_text)[0].tolist()
    if bad:
        raise ValueError(f'__PRELINK_TEXT 头之外的内容变了，首个旧地址 {lo + bad[0]:#x}')
    # 7. 内核本体代码一字未动
    for name in ('__TEXT_EXEC', '__KLD'):
        if old.read(so[name]['vm'], so[name]['vs']) != new.read(sn[name]['vm'], sn[name]['vs']):
            raise ValueError(f'内核 {name} 被改动')
    return dict(headers=len(hn), slots=len(s_new), adrp_changed=changed)
