"""macOS fileset KC（arm64e，带符号）只读解析：条目、段/节、符号、链式修正（格式 8 KERNEL_CACHE）、stub。"""
import bisect
import plistlib
import struct
from collections import namedtuple

Fix = namedtuple("Fix", "target auth key addr_div div")
LC_SEGMENT_64, LC_SYMTAB, LC_FILESET_ENTRY, LC_DYLD_CHAINED_FIXUPS = 0x19, 0x2, 0x80000035, 0x80000034


def _cstr(d, a):
    return d[a:d.index(b"\0", a)].decode()


class Fileset:
    def __init__(self, path):
        self.d = d = open(path, "rb").read()
        self.entries = {}
        self.top = []
        n = struct.unpack_from("<I", d, 16)[0]
        p = 32
        for _ in range(n):
            cmd, sz = struct.unpack_from("<II", d, p)
            if cmd == LC_FILESET_ENTRY:
                vm, fo, so = struct.unpack_from("<QQI", d, p + 8)
                self.entries[_cstr(d, p + so)] = fo
            elif cmd == LC_SEGMENT_64:
                name = d[p + 8:p + 24].rstrip(b"\0").decode()
                vm, vs, fo, fs = struct.unpack_from("<QQQQ", d, p + 24)
                self.top.append((name, vm, vs, fo, fs))
                if name == "__PRELINK_INFO":
                    self.info = plistlib.loads(d[fo:fo + fs].rstrip(b"\0"))
            elif cmd == LC_DYLD_CHAINED_FIXUPS:
                self._fix_at = struct.unpack_from("<II", d, p + 8)
            p += sz
        self.base = self.top[0][1]
        self.kseg, self.syms, segs = {}, {}, []
        for b, fo in self.entries.items():
            sg, sym = self._macho(fo)
            self.kseg[b] = sg
            segs += [(s["vm"], s["vs"], s["fo"], s["name"], b) for s in sg if s["name"] != "__LINKEDIT"]
            for name, value in sym:
                self.syms.setdefault(name, (value, b))
        self.segs = sorted(segs)
        self.by_addr = {}
        for name, (v, b) in sorted(self.syms.items()):
            self.by_addr.setdefault(v, name)
        self.sorted_addr = sorted(self.by_addr)
        self._fix = None
        self.kinfo = {e["CFBundleIdentifier"]: e for e in self.info["_PrelinkInfoDictionary"]}

    def _macho(self, fo):
        d = self.d
        n = struct.unpack_from("<I", d, fo + 16)[0]
        p, segs, sym = fo + 32, [], []
        for _ in range(n):
            cmd, sz = struct.unpack_from("<II", d, p)
            if cmd == LC_SEGMENT_64:
                name = d[p + 8:p + 24].rstrip(b"\0").decode()
                vm, vs, sfo, fs = struct.unpack_from("<QQQQ", d, p + 24)
                secs = []
                for i in range(struct.unpack_from("<I", d, p + 64)[0]):
                    q = p + 72 + 80 * i
                    secs.append(dict(name=d[q:q + 16].rstrip(b"\0").decode(),
                                     addr=struct.unpack_from("<Q", d, q + 32)[0],
                                     size=struct.unpack_from("<Q", d, q + 40)[0],
                                     align=struct.unpack_from("<I", d, q + 52)[0],
                                     flags=struct.unpack_from("<I", d, q + 64)[0]))
                segs.append(dict(name=name, vm=vm, vs=vs, fo=sfo, fs=fs, sections=secs))
            elif cmd == LC_SYMTAB:
                symoff, nsyms, stroff, _ = struct.unpack_from("<IIII", d, p + 8)
                for i in range(nsyms):
                    nx, ntype, _, _, nval = struct.unpack_from("<IBBHQ", d, symoff + 16 * i)
                    if ntype & 0xe0 or not nval or (ntype & 0x0e) != 0x0e:
                        continue
                    sym.append((_cstr(d, stroff + nx), nval))
            p += sz
        return segs, sym

    # ---- 地址
    def _seg(self, va):
        i = bisect.bisect_right(self.segs, (va, 1 << 64)) - 1
        if i >= 0:
            s = self.segs[i]
            if s[0] <= va < s[0] + s[1]:
                return s
        return None

    def owner(self, va):
        s = self._seg(va)
        return (s[4], s[3]) if s else (None, None)

    def read(self, va, n):
        s = self._seg(va)
        if s is None or va + n > s[0] + s[1]:
            raise ValueError(f"地址不在文件里: {va:#x}+{n:#x}")
        o = s[2] + va - s[0]
        return self.d[o:o + n]

    def u64(self, va):
        return struct.unpack("<Q", self.read(va, 8))[0]

    def sym_at(self, va):
        return self.by_addr.get(va)

    def names_at(self, va):
        if not hasattr(self, "_names"):
            self._names = {}
            for n, (v, _) in self.syms.items():
                self._names.setdefault(v, []).append(n)
        return self._names.get(va, [])

    def section(self, bundle, seg, sect):
        for s in self.kseg[bundle]:
            if s["name"] == seg:
                for x in s["sections"]:
                    if x["name"] == sect:
                        return x
        return None

    # ---- 链式修正
    @property
    def fixups(self):
        if self._fix is not None:
            return self._fix
        d = self.d
        off, _ = self._fix_at
        starts = struct.unpack_from("<I", d, off + 4)[0]
        st = off + starts
        out = {}
        for i in range(struct.unpack_from("<I", d, st)[0]):
            so = struct.unpack_from("<I", d, st + 4 + 4 * i)[0]
            if not so:
                continue
            q = st + so
            _, psize, fmt, _, _, pcount = struct.unpack_from("<IHHQIH", d, q)
            if fmt != 8:
                raise ValueError(f"链式修正格式 {fmt} 不是 KERNEL_CACHE")
            _, seg_vm, _, seg_fo, _ = self.top[i]
            for pg in range(pcount):
                start = struct.unpack_from("<H", d, q + 22 + 2 * pg)[0]
                if start == 0xffff:
                    continue
                loc = seg_fo + pg * psize + start
                while True:
                    v = struct.unpack_from("<Q", d, loc)[0]
                    out[seg_vm + loc - seg_fo] = Fix(self.base + (v & 0x3fffffff), v >> 63,
                                                     (v >> 49) & 3, (v >> 48) & 1, (v >> 32) & 0xffff)
                    nxt = (v >> 51) & 0xfff
                    if not nxt:
                        break
                    loc += nxt * 4
        self._fix = out
        return out

    def stubs(self, bundle):
        """__auth_stubs：adrp x17 / add x17 / ldr x16,[x17] / braa x16,x17 → {stub: 目标}。"""
        out = {}
        for name in ("__auth_stubs", "__stubs"):
            sec = self.section(bundle, "__TEXT_EXEC", name)
            if not sec:
                continue
            raw = self.read(sec["addr"], sec["size"])
            step = 16 if name == "__auth_stubs" else 12
            for i in range(0, len(raw) - step + 1, step):
                pc = sec["addr"] + i
                w0, w1 = struct.unpack_from("<II", raw, i)
                if w0 & 0x9f000000 != 0x90000000:
                    raise ValueError(f"stub {pc:#x} 不是 adrp")
                page = adrp_target(pc, w0)
                lo = (w1 >> 10) & 0xfff
                got = page + (lo if name == "__auth_stubs" else lo * 8)
                out[pc] = self.fixups[got].target
        return out


def adrp_target(pc, w):
    imm = ((w >> 29) & 3) | (((w >> 5) & 0x7ffff) << 2)
    imm = (imm ^ 0x100000) - 0x100000
    return (pc & ~0xfff) + (imm << 12)
