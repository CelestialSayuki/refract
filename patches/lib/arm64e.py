"""arm64e 用户态改写到 ARMv8.0（A7–A10 一类无 PAC 核心）。

PAC 一律当成恒等：签名、认证、剥离都不改指针，改完后签名与验证两边一致；
带认证的跳转/返回/加载改成普通版本，均为等长一对一替换。改不了的（LSE、FP16、
fjcvtzs、写回或大负偏移的 ldraa 等）原样留着，计数交给内核陷入模拟或后续跳板。

只改 S_ATTR_PURE/SOME_INSTRUCTIONS 段；签名按 4K 页重算，cdhash 交给 TrustCache。
"""
import hashlib
import mmap
import os
import struct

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
    ("fjcvtzs", 0xFFFFFC00, 0x1E7E0000),
    ("fp16", 0xFFE00000, 0x1EE00000),
    ("fmadd16", 0xFFC00000, 0x1FC00000),
    ("sha3", 0xFF000000, 0xCE000000),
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
    rest = int(np.count_nonzero(ldra & ~(pos | neg)))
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


def _hash(kind, chunk):
    if kind == 1:
        return hashlib.sha1(chunk).digest()
    if kind in (2, 3):
        return hashlib.sha256(chunk).digest()
    raise ValueError(f"未知 CodeDirectory 哈希类型 {kind}")


def rehash_macho(data):
    """重算薄 Mach-O 内嵌签名的代码页哈希（页大小不变）；返回 [(cdhash20, 类型)]。"""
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
    out = []
    for i in range(count):
        typ, o = struct.unpack_from(">II", data, off + 12 + i * 8)
        cd = off + o
        if struct.unpack_from(">I", data, cd)[0] != 0xFADE0C02:
            continue
        hash_off, = struct.unpack_from(">I", data, cd + 0x10)
        n_code, limit = struct.unpack_from(">II", data, cd + 0x1C)
        hsize, htype, page = data[cd + 0x24], data[cd + 0x25], data[cd + 0x27]
        step = 1 << page if page else limit
        for k in range(n_code):
            start = k * step
            digest = _hash(htype, bytes(data[start:min(start + step, limit)]))[:hsize]
            data[cd + hash_off + k * hsize:cd + hash_off + (k + 1) * hsize] = digest
        length = struct.unpack_from(">I", data, cd + 4)[0]
        out.append((_hash(htype, bytes(data[cd:cd + length]))[:20], htype))
    return out


# ---- dyld shared cache（主文件 + 子缓存） ----

def _maps(buf):
    mo, mc = struct.unpack_from("<II", buf, 0x10)
    return [struct.unpack_from("<QQQ", buf, mo + i * 32) for i in range(mc)]


def dsc_rewrite(paths):
    """原地改写一组可写的 DSC 文件（paths[0] 为主文件）；返回统计。"""
    files = []
    for path in paths:
        fd = os.open(path, os.O_RDWR)
        mm = mmap.mmap(fd, 0)
        os.close(fd)
        files.append(mm)
    try:
        table = [(a, s, o, mm) for mm in files for a, s, o in _maps(mm)]

        def locate(va):
            for a, s, o, mm in table:
                if a <= va < a + s:
                    return mm, o + va - a, a + s - va
            return None, 0, 0

        main = files[0]
        io, ic = struct.unpack_from("<II", main, 0x18)
        if io == 0:
            io, ic = struct.unpack_from("<II", main, 0x1C0)
        seen, total = set(), {"images": 0}
        for i in range(ic):
            addr = struct.unpack_from("<Q", main, io + i * 32)[0]
            if addr in seen:
                continue
            seen.add(addr)
            mm, hoff, _ = locate(addr)
            if mm is None:
                continue
            total["images"] += 1
            for va, size, _ in macho_sections(mm, hoff):
                tm, toff, avail = locate(va)
                if tm is None:
                    continue
                n = min(size, avail) // 4
                words = np.frombuffer(tm, dtype=np.uint32, count=n, offset=toff)
                words = words.copy()
                merge(total, rewrite(words))
                tm[toff:toff + n * 4] = words.tobytes()
        for mm in files:
            mm.flush()
        return total
    finally:
        for mm in files:
            mm.close()


def dsc_resign(path, page_shift=12):
    """子缓存签名改成 4K 页并重算（CMS/requirements 原样）；返回 cdhash20。"""
    with open(path, "r+b") as f:
        head = f.read(0x40)
        off, size = struct.unpack_from("<QQ", head, 0x28)
        f.seek(0, 2)
        if off + size != f.tell():
            raise ValueError(f"{path}: 签名不在文件末尾")
        f.seek(off)
        sb = f.read(size)
        magic, _, count = struct.unpack_from(">III", sb)
        if magic != 0xFADE0CC0:
            raise ValueError(f"{path}: 不是 SuperBlob")
        blobs = []
        for i in range(count):
            typ, o = struct.unpack_from(">II", sb, 12 + i * 8)
            blen = struct.unpack_from(">I", sb, o + 4)[0]
            blobs.append([typ, sb[o:o + blen]])
        cd = next(b for b in blobs if b[0] == 0)[1]
        hash_off = struct.unpack_from(">I", cd, 0x10)[0]
        n_code, limit = struct.unpack_from(">II", cd, 0x1C)
        if (struct.unpack_from(">I", cd)[0] != 0xFADE0C02 or cd[37] != 2 or cd[36] != 32
                or limit != off or hash_off + n_code * 32 != len(cd)):
            raise ValueError(f"{path}: CD 不是预期格式")
        page = 1 << page_shift
        slots = (limit + page - 1) // page
        cd_len = hash_off + slots * 32
        sb_len = 12 + count * 8 + sum(cd_len if t == 0 else len(b) for t, b in blobs)
        new_size = (sb_len + 0x3FFF) & ~0x3FFF
        f.seek(0x30)
        f.write(struct.pack("<Q", new_size))   # 头在第 0 页，先改再算哈希
        f.flush()
        mm = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
        try:
            hashes = b"".join(hashlib.sha256(mm[p:min(p + page, limit)]).digest()
                              for p in range(0, limit, page))
        finally:
            mm.close()
        new_cd = bytearray(cd[:hash_off]) + hashes
        struct.pack_into(">I", new_cd, 4, len(new_cd))
        struct.pack_into(">I", new_cd, 0x1C, slots)
        new_cd[0x27] = page_shift
        for b in blobs:
            if b[0] == 0:
                b[1] = bytes(new_cd)
        out = bytearray(struct.pack(">III", 0xFADE0CC0, sb_len, count))
        pos = 12 + count * 8
        for typ, b in blobs:
            out += struct.pack(">II", typ, pos)
            pos += len(b)
        for _, b in blobs:
            out += b
        out += bytes(new_size - len(out))
        f.seek(off)
        f.write(out)
        f.truncate()
    return hashlib.sha256(new_cd).digest()[:20]


def macho_rewrite(data):
    """薄 arm64e Mach-O：改写指令、按需改标 arm64、重算签名。返回 (统计, cdhashes)。"""
    total = {}
    for _, size, off in macho_sections(data):
        n = size // 4
        words = np.frombuffer(bytes(data[off:off + n * 4]), dtype=np.uint32).copy()
        merge(total, rewrite(words))
        data[off:off + n * 4] = words.tobytes()
    if as_arm64_process(data):
        total["arm64_process"] = 1
    return total, rehash_macho(data)
