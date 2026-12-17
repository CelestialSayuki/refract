"""iOS 旧式 prelinked KC 里一个 kext 的只读视图（kext 无符号）：段/节、stub → 内核目标、函数入口、
OSMetaClass 注册（类名、gMetaClass、父类、大小、MetaClass vtable）与类 vtable。"""
import struct

from patches.system.macos12.impl.kc.kextport.fileset import adrp_target


class Prelinked:
    def __init__(self, kernel, bundle):
        self.k, self.b = kernel, bundle
        hdr = kernel.offset(kernel.kexts[bundle]["_PrelinkExecutableLoadAddr"])
        self.segs = [s for s in kernel.segments(hdr) if s["name"] != "__LINKEDIT"]
        self.sec = {(s["name"], x["name"]): (x["addr"], x["size"]) for s in self.segs for x in s["sections"]}
        self.text = self.sec[("__TEXT_EXEC", "__text")]
        self.stubs = {}
        a, n = self.sec.get(("__TEXT_EXEC", "__stubs"), (0, 0))
        raw = kernel.read(a, n) if n else b""
        for i in range(0, n - 11, 12):
            w0, w1, w2 = struct.unpack_from("<III", raw, i)
            if w0 & 0x9f00001f != 0x90000010 or w1 & 0xffc003ff != 0xf9400210 or w2 != 0xd61f0200:
                raise ValueError(f"{bundle} stub {a + i:#x} 形态不认识")
            got = adrp_target(a + i, w0) + ((w1 >> 10) & 0xfff) * 8
            self.stubs[a + i] = struct.unpack("<Q", kernel.read(got, 8))[0]
        self.words = struct.unpack(f"<{self.text[1] // 4}I", kernel.read(*self.text))

    def inside(self, va):
        return any(s["vm"] <= va < s["vm"] + s["vs"] for s in self.segs)

    def resolve(self, va):
        """bl 目标：stub 换成它指向的地址。"""
        return self.stubs.get(va, va)

    def word(self, va):
        return self.words[(va - self.text[0]) // 4]

    def calls(self, start, end):
        """[start,end) 里 bl 的目标（stub 已解析），按出现顺序。"""
        out = []
        for va in range(start, end, 4):
            w = self.word(va)
            if w & 0xfc000000 == 0x94000000:
                out.append(self.resolve(va + ((((w & 0x3ffffff) ^ 0x2000000) - 0x2000000) << 2)))
        return out

    def functions(self):
        """函数入口：bl 目标 + vtable/指针表里指向 __text 的值 + 已知入口（调用方补）。"""
        lo, size = self.text
        starts = {lo}
        for va in range(lo, lo + size, 4):
            w = self.word(va)
            if w & 0xfc000000 == 0x94000000:
                t = va + ((((w & 0x3ffffff) ^ 0x2000000) - 0x2000000) << 2)
                if lo <= t < lo + size:
                    starts.add(t)
        for s in self.segs:
            if s["name"].startswith("__DATA"):
                raw = self.k.read(s["vm"], s["vs"])
                for i in range(0, len(raw) - 7, 8):
                    v = struct.unpack_from("<Q", raw, i)[0]
                    if lo <= v < lo + size:
                        starts.add(v)
        return sorted(starts)

    def track(self, start, end, on_bl=None, on_str=None):
        """线性跑 [start,end)：adrp/add/adr/mov 立即数与寄存器拷贝；bl 时回调 on_bl(pc, target, regs)，
        str xS,[xB] 时回调 on_str(pc, val_S, val_B)。regs 只记常量。"""
        regs = {}
        for va in range(start, end, 4):
            w = self.word(va)
            rd = w & 31
            if w & 0x9f000000 == 0x90000000:
                regs[rd] = adrp_target(va, w)
            elif w & 0x9f000000 == 0x10000000:
                imm = ((w >> 29) & 3) | (((w >> 5) & 0x7ffff) << 2)
                regs[rd] = va + ((imm ^ 0x100000) - 0x100000)
            elif w & 0xff800000 == 0x91000000:                 # add xd, xn, #imm
                rn = (w >> 5) & 31
                sh = 12 if w & 0x400000 else 0
                regs[rd] = regs[rn] + (((w >> 10) & 0xfff) << sh) if rn in regs else regs.pop(rd, None)
                if regs.get(rd) is None:
                    regs.pop(rd, None)
            elif w & 0x7f800000 == 0x52800000:                 # movz
                regs[rd] = ((w >> 5) & 0xffff) << (16 * ((w >> 21) & 3))
            elif w & 0x7fe0ffe0 == 0x2a0003e0:                 # mov xd, xm（orr xd, xzr, xm）
                rm = (w >> 16) & 31
                if rm in regs:
                    regs[rd] = regs[rm]
                else:
                    regs.pop(rd, None)
            elif w & 0xffc00000 == 0xf9400000:                 # ldr xd, [xn, #imm]：只解 __got
                rn = (w >> 5) & 31
                a = regs.get(rn, 0) + ((w >> 10) & 0xfff) * 8
                g, gs = self.sec.get(("__DATA_CONST", "__got"), (0, 0))
                if rn in regs and g <= a < g + gs:
                    regs[rd] = struct.unpack("<Q", self.k.read(a, 8))[0]
                else:
                    regs.pop(rd, None)
            elif w & 0xfc000000 == 0x94000000:
                t = self.resolve(va + ((((w & 0x3ffffff) ^ 0x2000000) - 0x2000000) << 2))
                ret = on_bl(va, t, dict(regs)) if on_bl else None
                for r in range(19):
                    regs.pop(r, None)
                if ret is not None:                             # 回调可指定返回值（构造函数返回 this）
                    regs[0] = ret
            elif w & 0xffc00000 == 0xf9000000:                 # str xt, [xn, #imm]
                if on_str and ((w >> 10) & 0xfff) == 0:
                    on_str(va, regs.get(rd), regs.get((w >> 5) & 31))
            elif w & 0xfc000000 == 0x14000000 or w & 0xfffffc1f == 0xd65f0000:
                regs = {}                                       # b / ret：函数（块）结束
            elif w & 0x1f000000 in (0x0b000000, 0x0a000000, 0x12000000, 0x13000000, 0x1a000000) \
                    or (w & 0x3b000000 == 0x39000000 and w & 0x00400000):
                regs.pop(rd, None)                              # 其它写 rd 的算术/装载：保守清掉

    def classes(self, meta_ctor):
        """OSMetaClass::OSMetaClass(name, super, size) 调用 → {类名: dict(meta, super_meta, size, meta_vt)}。"""
        out, pending = {}, {}
        lo, size = self.text

        def on_bl(pc, t, regs):
            if t != meta_ctor or 0 not in regs or 1 not in regs:
                return
            name = self.k.read(regs[1], 96).split(b"\0")[0].decode()
            pending[regs[0]] = name
            out[name] = dict(meta=regs[0], super_meta=regs.get(2), size=regs.get(3), meta_vt=None)
            return regs[0]

        def on_str(pc, val, base):
            if base in pending and val is not None:
                out[pending.pop(base)]["meta_vt"] = val - 16
        self.track(lo, lo + size, on_bl, on_str)
        return out

    def stored_vtables(self, start, end):
        """函数里 str 到对象首字的常量（vtable 地址点），按顺序。"""
        got = []
        self.track(start, end, on_str=lambda pc, v, b: got.append(v) if v and b is None else None)
        return got
