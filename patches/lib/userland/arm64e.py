"""arm64e 用户态改写到 ARMv8.0（A7–A10 一类无 PAC 核心）。

PAC 一律当成恒等：签名、认证、剥离都不改指针，改完后签名与验证两边一致；
带认证的跳转/返回/加载改成普通版本，均为等长一对一替换。
fjcvtzs 不改写：换成 fcvtzs 在 |x| >= 2^31 时会饱和而不是按 JS ToInt32 取模，JavaScriptCore 的 C++ 路径
（LLInt/Baseline 的 toInt32）就会算错；内核已能按硬件语义陷入模拟（patches/lib/kernel/fp16_emul.c）。
改不了的（LSE、FP16、fjcvtzs、大偏移的 ldraa 等）原样留着，计数交给内核陷入模拟或后续跳板。

只改 S_ATTR_PURE/SOME_INSTRUCTIONS 段；签名按 4K 页重算，cdhash 交给 TrustCache。
"""
import hashlib
import mmap
import os
import plistlib
import struct
from concurrent.futures import ProcessPoolExecutor

import numpy as np

NOP = 0xD503201F
RET = 0xD65F03C0

CPU_ARM64 = 0x0100000C
SUB_ARM64E = 2
MH_MAGIC_64 = 0xFEEDFACF
LC_SEGMENT_64 = 0x19
LC_CODE_SIGNATURE = 0x1D
SECT_INSN = 0x80000400

# 留给内核陷入或跳板的指令：(名字, 掩码, 值)
LEFT = (
    ("lse", 0x3F200C00, 0x38200000),
    ("cas", 0x3FA07C00, 0x08A07C00),
    ("casp", 0xBFA07C00, 0x08207C00),
    ("ldapur", 0x3F200C00, 0x19000000),
    ("fp16", 0xFFE00000, 0x1EE00000),
    ("fmadd16", 0xFFC00000, 0x1FC00000),
    ("sha3", 0xFF000000, 0xCE000000),
    ("fjcvtzs", 0xFFFFFC00, 0x1E7E0000),
)


def rewrite(words):
    """原地改写一段 uint32 指令；返回 {类别: 条数}。"""
    w = words.copy()
    stats = {}

    def put(name, mask, new):
        n = int(np.count_nonzero(mask))
        if n:
            words[mask] = new[mask] if isinstance(new, np.ndarray) else new
            stats[name] = stats.get(name, 0) + n

    put("retab", (w == 0xD65F0BFF) | (w == 0xD65F0FFF), RET)
    # br/blr{aa,ab}{,z} → br/blr Xn（bit21 区分 blr）
    put("braa", (w & 0xFEDFF800) == 0xD61F0800, np.uint32(0xD61F0000) | (w & 0x002003E0))
    # pacia/pacib/pacda/pacdb/autia…/paciza…/autdzb/xpaci/xpacd：都只改 Rd 自身
    put("pac", ((w & 0xFFFF0000) == 0xDAC10000) & (((w >> 10) & 0x3F) <= 0x11), NOP)
    # pacga Xd, Xn, Xm → mov Xd, xzr（哈希恒为 0，两边比较仍一致）
    put("pacga", (w & 0xFFE0FC00) == 0x9AC03000, np.uint32(0xAA1F03E0) | (w & 0x1F))

    ldra = (w & 0xFF200400) == 0xF8200400
    wb = ((w >> 11) & 1).astype(bool)
    simm = (((w >> 22) & 1) << 9 | ((w >> 12) & 0x1FF)).astype(np.int32)
    simm = np.where(simm & 0x200, simm - 0x400, simm) * 8
    keep = w & 0x3FF
    pos = ldra & ~wb & (simm >= 0)
    put("ldraa", pos, np.uint32(0xF9400000) | ((simm.astype(np.uint32) >> 3) << 10) | keep)
    neg = ldra & ~wb & (simm < 0) & (simm >= -256)
    put("ldraa", neg, np.uint32(0xF8400000) | ((simm.astype(np.uint32) & 0x1FF) << 12) | keep)
    # 写回形式 ldraa Xt, [Xn, #s]! 与前变址 ldr Xt, [Xn, #s]! 等价（指针未签名时）；imm9 只到 ±256。
    # libc++abi 的 __dynamic_cast 走类型层次时每层一条，留给内核模拟就是每次 dynamic_cast 都陷入。
    pre = ldra & wb & (simm >= -256) & (simm < 256)
    put("ldraa", pre, np.uint32(0xF8400C00) | ((simm.astype(np.uint32) & 0x1FF) << 12) | keep)
    rest = int(np.count_nonzero(ldra & ~(pos | neg | pre)))
    if rest:
        stats["left.ldraa"] = rest

    # ldapr → ldar（更强的序，语义仍正确）
    put("ldapr", (w & 0x3FFFFC00) == 0x38BFC000, np.uint32(0x08DFFC00) | (w & 0xC00003FF))

    out = words
    for name, mask, value in LEFT:
        n = int(np.count_nonzero((out & mask) == value))
        if n:
            stats[f"left.{name}"] = n
    return stats


def merge(total, stats):
    for k, v in stats.items():
        total[k] = total.get(k, 0) + v
    return total


def _u32(buf, off):
    return struct.unpack_from("<I", buf, off)[0]


def macho_sections(buf, base=0):
    """薄 Mach-O 的指令段：[(addr, size, fileoff)]；fileoff 相对 base。"""
    ncmds = _u32(buf, base + 16)
    p = base + 32
    out = []
    for _ in range(ncmds):
        cmd, size = struct.unpack_from("<II", buf, p)
        if cmd == LC_SEGMENT_64:
            nsect = _u32(buf, p + 64)
            for j in range(nsect):
                s = p + 72 + j * 80
                addr, ssize, off = struct.unpack_from("<QQI", buf, s + 32)
                if _u32(buf, s + 64) & SECT_INSN and ssize:
                    out.append((addr, ssize, off))
        p += size
    return out


def thin_arm64e(data):
    """胖二进制取 arm64e 切片；薄 arm64e 原样返回；没有 arm64e 返回 None。"""
    magic = struct.unpack_from(">I", data, 0)[0]
    if magic in (0xCAFEBABE, 0xCAFEBABF):
        n = struct.unpack_from(">I", data, 4)[0]
        wide = magic == 0xCAFEBABF
        for i in range(n):
            if wide:
                ct, st, off, size = struct.unpack_from(">IIQQ", data, 8 + i * 32)
            else:
                ct, st, off, size = struct.unpack_from(">IIII", data, 8 + i * 20)
            if ct == CPU_ARM64 and st & 0xFF == SUB_ARM64E:
                return bytearray(data[off:off + size])
        return None
    if _u32(data, 0) == MH_MAGIC_64:
        ct, st = struct.unpack_from("<II", data, 4)
        if ct == CPU_ARM64 and st & 0xFF == SUB_ARM64E:
            return bytearray(data)
    return None


def as_arm64_process(data):
    """主程序与 dyld 改标成 arm64（ARM64_ALL）：内核按 arm64 进程启动，dyld 走
    keysOff（M1 上 arm64 进程用 arm64e 系统库的同一路径），库保持 arm64e。"""
    if _u32(data, 12) in (2, 7):           # MH_EXECUTE / MH_DYLINKER
        struct.pack_into("<I", data, 8, 0)
        return True
    return False


def _uleb(b, i):
    v = s = 0
    while True:
        c = b[i]
        i += 1
        v |= (c & 0x7F) << s
        s += 7
        if c < 0x80:
            return v, i


def _sleb(b, i):
    v = s = 0
    while True:
        c = b[i]
        i += 1
        v |= (c & 0x7F) << s
        s += 7
        if c < 0x80:
            return (v - (1 << s) if c & 0x40 else v), i


def threaded_to_chained(data, empty_exports=False):
    """老 arm64e 主程序（LC_DYLD_INFO threaded bind）改成 LC_DYLD_CHAINED_FIXUPS：dyld 只在
    arm64e 镜像上认 threaded bind，改标 arm64 后会报 bad bind opcode。数据段里的链本身就是
    DYLD_CHAINED_PTR_ARM64E 格式（同一位布局），只需重写元数据。原地放在 bind（+export）区。"""
    ncmds, sizeofcmds = struct.unpack_from("<II", data, 16)
    p, segs, info = 32, [], None
    for _ in range(ncmds):
        cmd, size = struct.unpack_from("<II", data, p)
        if cmd == LC_SEGMENT_64:
            segs.append(struct.unpack_from("<QQQQ", data, p + 24))
        elif cmd in (0x22, 0x80000022):
            info = p
        p += size
    if info is None:
        return False
    rb_off, rb_size, bind_off, bind_size, weak_size, lazy_size = (
        struct.unpack_from("<IIII", data, info + 8) + struct.unpack_from("<I", data, info + 28)
        + struct.unpack_from("<I", data, info + 36))
    exp_off, exp_size = struct.unpack_from("<II", data, info + 40)
    if not bind_size or data[bind_off] != 0xD0:
        return False
    if rb_size or weak_size or lazy_size:
        raise ValueError("threaded bind 之外还有 rebase/weak/lazy")

    b = bytes(data[bind_off:bind_off + bind_size])
    i, lib, name, weak, addend, seg, off = 0, 0, b"", 0, 0, 0, 0
    table, starts = [], []
    while i < len(b):
        op, imm = b[i] & 0xF0, b[i] & 0x0F
        i += 1
        if op == 0x00:
            continue
        if op == 0x10:
            lib = imm
        elif op == 0x20:
            lib, i = _uleb(b, i)
        elif op == 0x30:
            lib = (imm | 0xF0) - 0x100 if imm else 0
        elif op == 0x40:
            j = b.index(0, i)
            name, weak, i = b[i:j], imm & 1, j + 1
        elif op == 0x50:
            pass
        elif op == 0x60:
            addend, i = _sleb(b, i)
        elif op == 0x70:
            seg = imm
            off, i = _uleb(b, i)
        elif op == 0x80:
            v, i = _uleb(b, i)
            off = (off + v) & (2**64 - 1)
        elif op == 0x90:
            table.append((lib, name, weak, addend))
        elif op == 0xD0 and imm == 0:
            _, i = _uleb(b, i)
        elif op == 0xD0 and imm == 1:
            starts.append((seg, off))
        else:
            raise ValueError(f"threaded bind 未知 opcode {b[i - 1]:#x}")

    page = 0x4000
    base = next(s[0] for s in segs if s[2] == 0 and s[3])     # __TEXT：mach 头地址
    # 64 位链不支持一页多起点：走完所有 threaded 链，按页重新串成一条
    per_seg = {}
    for seg, off in starts:
        while True:
            at = segs[seg][2] + off
            v, = struct.unpack_from("<Q", data, at)
            per_seg.setdefault(seg, {}).setdefault(off // page, []).append(off)
            if not (v >> 51) & 0x7FF:
                break
            off += ((v >> 51) & 0x7FF) * 8
    for seg, pages in per_seg.items():
        for pg, offs in pages.items():
            offs.sort()
            for k, off in enumerate(offs):
                at = segs[seg][2] + off
                v, = struct.unpack_from("<Q", data, at)
                nxt = (offs[k + 1] - off) // 8 if k + 1 < len(offs) else 0
                struct.pack_into("<Q", data, at, v & ~(0x7FF << 51) | nxt << 51)
            pages[pg] = offs[0] % page

    blob = bytearray(28)
    blob += b"\0" * (-len(blob) % 8)
    starts_off = len(blob)
    blob += struct.pack("<I", len(segs)) + b"\0" * (4 * len(segs))
    for idx in sorted(per_seg):
        blob += b"\0" * (-len(blob) % 8)
        struct.pack_into("<I", blob, starts_off + 4 + 4 * idx, len(blob) - starts_off)
        pages = per_seg[idx]
        count = max(pages) + 1
        words = [pages.get(pg, 0xFFFF) for pg in range(count)]
        size = 22 + 2 * count
        blob += struct.pack("<IHHQIH", size, page, 1, segs[idx][0] - base, 0, count)
        blob += struct.pack(f"<{len(words)}H", *words)
    blob += b"\0" * (-len(blob) % 4)
    imports_off = len(blob)
    adds = [t[3] for t in table]
    fmt = 1 if not any(adds) else 2 if all(-2**31 <= x < 2**31 for x in adds) else 3
    pool = bytearray()
    for lib, name, weak, add in table:
        if not -16 <= lib <= 255 or len(pool) >= 1 << 23:
            raise ValueError("chained import 字段越界")
        if fmt == 3:
            blob += struct.pack("<QQ", (lib & 0xFFFF) | weak << 16 | len(pool) << 32, add & (2**64 - 1))
        else:
            v = (lib & 0xFF) | weak << 8 | len(pool) << 9
            blob += struct.pack("<I", v) if fmt == 1 else struct.pack("<Ii", v, add)
        pool += name + b"\0"
    symbols_off = len(blob)
    blob += pool
    struct.pack_into("<7I", blob, 0, 0, starts_off, imports_off, symbols_off, len(table), fmt, 0)
    blob += b"\0" * (-len(blob) % 16)

    data[bind_off:bind_off + bind_size] = b"\0" * bind_size
    at = _insert_linkedit(data, len(blob))
    data[at:at + len(blob)] = blob
    cmds = struct.pack("<IIII", 0x80000034, 16, at, len(blob))
    # empty_exports：没有导出也留空的 trie。macOS 11 的 dyld 852 在 findShallowExportedSymbol 里不判空，dlsym 走到主程序就崩（Finder）
    if exp_size or empty_exports:
        cmds += struct.pack("<IIII", 0x80000033, 16, exp_off if exp_size else at, exp_size)
    shrink = 48 - len(cmds)
    end = 32 + sizeofcmds
    data[info:end] = cmds + bytes(data[info + 48:end]) + b"\0" * shrink
    struct.pack_into("<II", data, 16, ncmds + (len(cmds) // 16) - 1, sizeofcmds - shrink)
    return True


def _signature(data):
    """(LC_CODE_SIGNATURE 位置, __LINKEDIT 位置, 签名偏移, 签名大小, [(类型, blob)])。"""
    ncmds = _u32(data, 16)
    p, sigcmd, seg = 32, None, None
    for _ in range(ncmds):
        cmd, size = struct.unpack_from("<II", data, p)
        if cmd == LC_CODE_SIGNATURE:
            sigcmd = p
        elif cmd == LC_SEGMENT_64 and data[p + 8:p + 24].rstrip(b"\0") == b"__LINKEDIT":
            seg = p
        p += size
    sig_off, sig_size = struct.unpack_from("<II", data, sigcmd + 8)
    _, _, count = struct.unpack_from(">III", data, sig_off)
    blobs = []
    for i in range(count):
        typ, o = struct.unpack_from(">II", data, sig_off + 12 + i * 8)
        o += sig_off
        blobs.append((typ, bytearray(data[o:o + struct.unpack_from(">I", data, o + 4)[0]])))
    return sigcmd, seg, sig_off, sig_size, blobs


def _write_signature(data, sig, blobs, insert=0):
    """按 blobs 重排 SuperBlob 写回；insert>0 时先在签名前插零字节、CodeDirectory 补页槽
    （页哈希交给 rehash_macho）。签名区和 __LINKEDIT 按需变长。"""
    sigcmd, seg, sig_off, sig_size, _ = sig
    limit = sig_off + insert
    for _, blob in blobs:
        if insert and struct.unpack_from(">I", blob, 0)[0] == 0xFADE0C02:
            hash_off, = struct.unpack_from(">I", blob, 0x10)
            n_code, = struct.unpack_from(">I", blob, 0x1C)
            hsize, page = blob[0x24], blob[0x27]
            if not page or hash_off + n_code * hsize != len(blob):
                raise ValueError("CodeDirectory 布局不是页槽在末尾")
            grow = ((limit + (1 << page) - 1) >> page) - n_code
            blob += b"\0" * (grow * hsize)
            struct.pack_into(">II", blob, 0x1C, n_code + grow, limit)
            struct.pack_into(">I", blob, 4, len(blob))
    sb = bytearray(struct.pack(">III", 0xFADE0CC0, 0, len(blobs)))
    pos = 12 + 8 * len(blobs)
    for typ, blob in blobs:
        sb += struct.pack(">II", typ, pos)
        pos += len(blob)
    for _, blob in blobs:
        sb += blob
    struct.pack_into(">I", sb, 4, len(sb))
    size = max(sig_size, len(sb))
    size += -size % 16
    data[sig_off:sig_off + sig_size] = b"\0" * insert + sb + b"\0" * (size - len(sb))
    struct.pack_into("<II", data, sigcmd + 8, sig_off + insert, size)
    fileoff, = struct.unpack_from("<Q", data, seg + 40)
    filesize = len(data) - fileoff
    struct.pack_into("<Q", data, seg + 32, filesize + (-filesize % 0x4000))
    struct.pack_into("<Q", data, seg + 48, filesize)


def _insert_linkedit(data, n):
    """在内嵌签名前插 n 个零字节，返回插入位置。"""
    sig = _signature(data)
    _write_signature(data, sig, sig[4], n)
    return sig[2]


def _der_len(n):
    if n < 0x80:
        return bytes([n])
    raw = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(raw)]) + raw


def _der_items(buf):
    """DER SET 的元素原始编码列表。"""
    if buf[0] != 0x31:
        raise ValueError("DER 权限不是 SET")
    i, n = 2, buf[1]
    if n & 0x80:
        i, n = 2 + (n & 0x7F), int.from_bytes(buf[2:2 + (n & 0x7F)], "big")
    out, end = [], i + n
    while i < end:
        j, m = i + 2, buf[i + 1]
        if m & 0x80:
            j, m = i + 2 + (m & 0x7F), int.from_bytes(buf[i + 2:i + 2 + (m & 0x7F)], "big")
        out.append(bytes(buf[i:j + m]))
        i = j + m
    return out


def entitlements(data):
    """内嵌签名里的 XML 权限字典；没有返回 {}。"""
    for _, blob in _signature(data)[4]:
        if struct.unpack_from(">I", blob, 0)[0] == 0xFADE7171:
            return plistlib.loads(bytes(blob[8:]))
    return {}


def add_entitlements(data, keys):
    """给内嵌签名的 XML 与 DER 权限补布尔真值键（已有的跳过），并改 CodeDirectory 的对应特殊槽
    （-5 XML、-7 DER）。返回补了哪些键。"""
    sig = _signature(data)
    blobs = sig[4]
    xml = next((b for _, b in blobs if struct.unpack_from(">I", b, 0)[0] == 0xFADE7171), None)
    if xml is None:
        return []
    ents = plistlib.loads(bytes(xml[8:]))
    keys = [k for k in keys if k not in ents]
    if not keys:
        return []
    ents.update({k: True for k in keys})
    payload = plistlib.dumps(ents, fmt=plistlib.FMT_XML)
    xml[:] = struct.pack(">II", 0xFADE7171, 8 + len(payload)) + payload
    der = next((b for _, b in blobs if struct.unpack_from(">I", b, 0)[0] == 0xFADE7172), None)
    if der is not None:
        items = _der_items(der[8:])
        for k in keys:
            key = b"\x0c" + _der_len(len(k)) + k.encode()
            body = key + b"\x01\x01\x01"
            items.append(b"\x30" + _der_len(len(body)) + body)
        body = b"".join(sorted(items))
        payload = b"\x31" + _der_len(len(body)) + body
        der[:] = struct.pack(">II", 0xFADE7172, 8 + len(payload)) + payload
    _reseal(data, sig, blobs, xml, der)
    return keys


def _der_key(item):
    """DER 权限元素（SEQUENCE{UTF8String 键, 值}）的键。"""
    i = 2 + (item[1] & 0x7F if item[1] & 0x80 else 0)
    n = item[i + 1]
    j = i + 2
    if n & 0x80:
        j, n = i + 2 + (n & 0x7F), int.from_bytes(item[i + 2:i + 2 + (n & 0x7F)], "big")
    return bytes(item[j:j + n]).decode()


def remove_entitlements(data, keys):
    """从内嵌签名的 XML 与 DER 权限里删键，改 CodeDirectory 的对应特殊槽。返回删了哪些键。"""
    sig = _signature(data)
    blobs = sig[4]
    xml = next((b for _, b in blobs if struct.unpack_from(">I", b, 0)[0] == 0xFADE7171), None)
    if xml is None:
        return []
    ents = plistlib.loads(bytes(xml[8:]))
    keys = [k for k in keys if k in ents]
    if not keys:
        return []
    for k in keys:
        del ents[k]
    payload = plistlib.dumps(ents, fmt=plistlib.FMT_XML)
    xml[:] = struct.pack(">II", 0xFADE7171, 8 + len(payload)) + payload
    der = next((b for _, b in blobs if struct.unpack_from(">I", b, 0)[0] == 0xFADE7172), None)
    if der is not None:
        body = b"".join(i for i in _der_items(der[8:]) if _der_key(i) not in keys)
        payload = b"\x31" + _der_len(len(body)) + body
        der[:] = struct.pack(">II", 0xFADE7172, 8 + len(payload)) + payload
    _reseal(data, sig, blobs, xml, der)
    return keys


def _reseal(data, sig, blobs, xml, der):
    """权限 blob 改过后重算 CodeDirectory 的 -5（XML）、-7（DER）特殊槽并写回签名。"""
    for _, blob in blobs:
        if struct.unpack_from(">I", blob, 0)[0] != 0xFADE0C02:
            continue
        hash_off, n_special = struct.unpack_from(">II", blob, 0x10)[0], struct.unpack_from(">I", blob, 0x18)[0]
        hsize, htype = blob[0x24], blob[0x25]
        for slot, b in ((5, xml), (7, der)):
            if b is None:
                continue
            if slot > n_special:
                raise ValueError("CodeDirectory 特殊槽不够")
            blob[hash_off - slot * hsize:hash_off - (slot - 1) * hsize] = _hash(htype, bytes(b))[:hsize]
    _write_signature(data, sig, blobs)


def _hash(kind, chunk):
    if kind == 1:
        return hashlib.sha1(chunk).digest()
    if kind in (2, 3):
        return hashlib.sha256(chunk).digest()
    raise ValueError(f"未知 CodeDirectory 哈希类型 {kind}")


CS_ADHOC = 0x2
EMPTY_REQUIREMENTS = struct.pack(">III", 0xFADE0C01, 12, 0)
EMPTY_CMS = struct.pack(">II", 0xFADE0B01, 8)


def _make_adhoc(data, off, count):
    """代码改过：Apple 的 CMS 签的是原 CodeDirectory，必然验不过（用户态 SecStaticCode 报 -67061，
    securityd 拿它校验钥匙串访问控制 → apsd 等拒签）。改成 codesign 式 ad-hoc：CMS 换空壳、CD 置
    CS_ADHOC、指定要求换空集（否则 "anchor apple" 要求对 ad-hoc 报 -67050）；内核侧照旧靠信任缓存。"""
    req = None
    for i in range(count):
        typ, o = struct.unpack_from(">II", data, off + 12 + i * 8)
        if typ == 2:
            req = off + o
            data[req:req + 12] = EMPTY_REQUIREMENTS
        elif typ == 0x10000:
            data[off + o:off + o + 8] = EMPTY_CMS
    for i in range(count):
        typ, o = struct.unpack_from(">II", data, off + 12 + i * 8)
        cd = off + o
        if struct.unpack_from(">I", data, cd)[0] != 0xFADE0C02:
            continue
        flags, hash_off, n_special = struct.unpack_from(">III", data, cd + 0xC)
        struct.pack_into(">I", data, cd + 0xC, flags | CS_ADHOC)
        hsize, htype = data[cd + 0x24], data[cd + 0x25]
        if req is not None and n_special >= 2:
            at = cd + hash_off - 2 * hsize
            data[at:at + hsize] = _hash(htype, EMPTY_REQUIREMENTS)[:hsize]


def rehash_macho(data):
    """重算薄 Mach-O 内嵌签名的代码页哈希（页大小不变），代码有变就转成 ad-hoc（见 _make_adhoc）；
    返回 [(cdhash20, 类型)]。"""
    ncmds = _u32(data, 16)
    p = 32
    sig = None
    for _ in range(ncmds):
        cmd, size = struct.unpack_from("<II", data, p)
        if cmd == LC_CODE_SIGNATURE:
            sig = struct.unpack_from("<II", data, p + 8)
        p += size
    if sig is None:
        return []
    off = sig[0]
    magic, _, count = struct.unpack_from(">III", data, off)
    if magic != 0xFADE0CC0:
        raise ValueError("签名不是 SuperBlob")
    out, changed, cds = [], False, []
    for i in range(count):
        typ, o = struct.unpack_from(">II", data, off + 12 + i * 8)
        cd = off + o
        if struct.unpack_from(">I", data, cd)[0] != 0xFADE0C02:
            continue
        cds.append(cd)
        hash_off, = struct.unpack_from(">I", data, cd + 0x10)
        n_code, limit = struct.unpack_from(">II", data, cd + 0x1C)
        hsize, htype, page = data[cd + 0x24], data[cd + 0x25], data[cd + 0x27]
        step = 1 << page if page else limit
        for k in range(n_code):
            start = k * step
            digest = _hash(htype, bytes(data[start:min(start + step, limit)]))[:hsize]
            slot = slice(cd + hash_off + k * hsize, cd + hash_off + (k + 1) * hsize)
            if data[slot] != digest:
                data[slot] = digest
                changed = True
    if changed:
        _make_adhoc(data, off, count)
    for cd in cds:
        htype = data[cd + 0x25]
        length = struct.unpack_from(">I", data, cd + 4)[0]
        out.append((_hash(htype, bytes(data[cd:cd + length]))[:20], htype))
    return out


# ---- dyld shared cache（主文件 + 子缓存） ----

def _maps(buf):
    mo, mc = struct.unpack_from("<II", buf, 0x10)
    return [struct.unpack_from("<QQQ", buf, mo + i * 32) for i in range(mc)]


CHUNK = 8 << 20                                   # 并行改写的切块大小
_fds = []


def _dsc_sections(files):
    """(镜像数, [(文件序号, 文件偏移, 字节数)])：缓存里所有镜像的指令段，去重。"""
    table = [(a, s, o, k) for k, mm in enumerate(files) for a, s, o in _maps(mm)]

    def locate(va):
        return next(((k, o + va - a, a + s - va) for a, s, o, k in table if a <= va < a + s), (None, 0, 0))

    main = files[0]
    io, ic = struct.unpack_from("<II", main, 0x18)
    if io == 0:
        io, ic = struct.unpack_from("<II", main, 0x1C0)
    seen, out, images = set(), set(), 0
    for i in range(ic):
        addr = struct.unpack_from("<Q", main, io + i * 32)[0]
        if addr in seen:
            continue
        seen.add(addr)
        k, hoff, _ = locate(addr)
        if k is None:
            continue
        images += 1
        for va, size, _ in macho_sections(files[k], hoff):
            t, off, avail = locate(va)
            if t is not None:
                out.add((t, off, min(size, avail) // 4 * 4))
    return images, sorted(out)


def _dsc_open(paths):
    _fds[:] = [os.open(p, os.O_RDWR) for p in paths]


def _dsc_chunk(job):
    k, off, size = job
    words = np.frombuffer(bytearray(os.pread(_fds[k], size, off)), np.uint32)
    stats = rewrite(words)
    if any(not name.startswith("left.") for name in stats):
        os.pwrite(_fds[k], words, off)
    return stats


def dsc_rewrite(paths):
    """原地改写一组可写的 DSC 文件（paths[0] 为主文件），多进程按块并行；返回统计。"""
    paths = [os.fspath(p) for p in paths]
    files = []
    for path in paths:
        fd = os.open(path, os.O_RDONLY)
        files.append(mmap.mmap(fd, 0, access=mmap.ACCESS_READ))
        os.close(fd)
    try:
        images, sections = _dsc_sections(files)
    finally:
        for mm in files:
            mm.close()
    jobs = sorted(((k, o + i, min(CHUNK, s - i)) for k, o, s in sections for i in range(0, s, CHUNK)), key=lambda t: -t[2])
    total = {"images": images}
    with ProcessPoolExecutor(min(8, os.cpu_count()), initializer=_dsc_open, initargs=(paths,)) as pool:
        for stats in pool.map(_dsc_chunk, jobs, chunksize=4):
            merge(total, stats)
    return total


def dsc_signature(blob, limit, page_shift, name, hash_pages):
    """子缓存的签名 blob 改成 1 << page_shift 的页重算（CMS / requirements 原样）；limit 是签名之前的长度。返回 (新 blob, cdhash20)。
    hash_pages(新 blob 长度) 先把长度写进文件头（头在第 0 页，要先改再算哈希），再给出各页的 sha256。"""
    magic, _, count = struct.unpack_from(">III", blob)
    if magic != 0xFADE0CC0:
        raise ValueError(f"{name}: 不是 SuperBlob")
    blobs = []
    for i in range(count):
        typ, o = struct.unpack_from(">II", blob, 12 + i * 8)
        blobs.append([typ, blob[o:o + struct.unpack_from(">I", blob, o + 4)[0]]])
    cd = next(b for t, b in blobs if t == 0)
    hash_off = struct.unpack_from(">I", cd, 0x10)[0]
    n_code, covered = struct.unpack_from(">II", cd, 0x1C)
    if (struct.unpack_from(">I", cd)[0] != 0xFADE0C02 or cd[37] != 2 or cd[36] != 32
            or covered != limit or hash_off + n_code * 32 != len(cd)):
        raise ValueError(f"{name}: CD 不是预期格式")
    slots = (limit + (1 << page_shift) - 1) >> page_shift
    length = 12 + count * 8 + sum(hash_off + slots * 32 if t == 0 else len(b) for t, b in blobs)
    size = (length + 0x3FFF) & ~0x3FFF
    new = bytearray(cd[:hash_off]) + b"".join(hash_pages(size))
    struct.pack_into(">I", new, 4, len(new))
    struct.pack_into(">I", new, 0x1C, slots)
    new[0x27] = page_shift
    blobs = [(t, bytes(new) if t == 0 else b) for t, b in blobs]
    out, pos = bytearray(struct.pack(">III", 0xFADE0CC0, length, count)), 12 + count * 8
    for typ, b in blobs:
        out += struct.pack(">II", typ, pos)
        pos += len(b)
    out += b"".join(b for _, b in blobs)
    return bytes(out).ljust(size, b"\0"), hashlib.sha256(new).digest()[:20]


def dsc_resign(path, page_shift=12):
    """子缓存文件原地换签名，返回 cdhash20。"""
    with open(path, "r+b") as f:
        off, size = struct.unpack_from("<QQ", f.read(0x40), 0x28)
        f.seek(0, 2)
        if off + size != f.tell():
            raise ValueError(f"{path}: 签名不在文件末尾")
        f.seek(off)
        blob = f.read(size)

        def hash_pages(new_size):
            f.seek(0x30)
            f.write(struct.pack("<Q", new_size))
            f.flush()
            page = 1 << page_shift
            with mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as mm:
                return [hashlib.sha256(mm[p:min(p + page, off)]).digest() for p in range(0, off, page)]
        out, cdhash = dsc_signature(blob, off, page_shift, path, hash_pages)
        f.seek(off)
        f.write(out)
        f.truncate()
    return cdhash


def macho_rewrite(data, aliases=None, empty_exports=False):
    """薄 arm64e Mach-O：改写指令、按需改标 arm64、重算签名。aliases={已有权限: 要补的权限}
    （目标内核认的名字不同时用）。返回 (统计, cdhashes)。"""
    total = {}
    for _, size, off in macho_sections(data):
        n = size // 4
        words = np.frombuffer(bytes(data[off:off + n * 4]), dtype=np.uint32).copy()
        merge(total, rewrite(words))
        data[off:off + n * 4] = words.tobytes()
    if _u32(data, 12) == 2 and threaded_to_chained(data, empty_exports):
        total["chained"] = 1
    if aliases:
        have = entitlements(data)
        if add_entitlements(data, [v for k, v in aliases.items() if have.get(k)]):
            total["entitlements"] = 1
    if as_arm64_process(data):
        total["arm64_process"] = 1
    return total, rehash_macho(data)
