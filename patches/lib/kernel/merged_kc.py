"""iOS 12 旧式「合并」KC 的 kext 视图（A7 的 12.5.8 内核就是这种）。

这种 KC 没有 __PRELINK_TEXT 里的独立 kext Mach-O，也没有符号：kext 的代码依次排在 __TEXT_EXEC 里，
每个 kext 前面只有一个 208 字节的桩头（MH_KEXT_BUNDLE，LC_SEGMENT_64 带一个 __text 节 + LC_UUID），
桩头里的地址是链式重定位编码（低 36 位 + 0xfffffff000000000）。桩头顺序 = prelink plist 里的 ModuleIndex。
kext 的 __TEXT/__DATA 部分没有边界信息，需要从代码引用反推（见 Kext.references）。

只读：不改内核。命令行：python3 -m patches.lib.kernel.merged_kc <kc12.raw> [bundle…]
"""
import re
import struct

import numpy as np

from patches.lib.epitaxy import isa

BASE = 0xfffffff000000000
STUB_MAGIC = re.compile(b"\xcf\xfa\xed\xfe\x0c\x00\x00\x01\x00\x00\x00\x00\x0b\x00\x00\x00\x02\x00\x00\x00")


def va_of(value):
    """链式重定位编码的指针 → 虚拟地址。"""
    return BASE | (value & 0xfffffffff)


class Stub:
    def __init__(self, index, offset, code, size, vmsize):
        self.index, self.offset, self.code, self.size, self.vmsize = index, offset, code, size, vmsize

    @property
    def end(self):
        return self.code + self.size

    def __repr__(self):
        return f"<Stub {self.index} code={self.code:#x}+{self.size:#x}>"


class MergedKC:
    def __init__(self, kernel):
        self.k = kernel
        self.stubs = []
        for match in STUB_MAGIC.finditer(kernel.data):
            at = match.start()
            vmaddr, vmsize = struct.unpack_from("<QQ", kernel.data, at + 32 + 24)
            code, size = struct.unpack_from("<QQ", kernel.data, at + 32 + 72 + 32)
            self.stubs.append(Stub(len(self.stubs), at, va_of(code), size, vmsize))
        self._cstring = next(x for s in kernel.segs if s["name"] == "__TEXT"
                             for x in s["sections"] if x["name"] == "__cstring")
        self._cstring_data = kernel.read(self._cstring["addr"], self._cstring["size"])

    def stub_of(self, bundle):
        """bundle 对应的桩头：下标就是 plist 的 ModuleIndex；没有代码段的桩头（纯 personality）size 为 0。"""
        index = self.k.kexts[bundle].get("ModuleIndex")
        if index is None or index >= len(self.stubs):
            return None
        return self.stubs[index]

    def code(self, stub):
        return self.k.read(stub.code, stub.size)

    def cstring(self, address):
        base = self._cstring["addr"]
        if not base <= address < base + self._cstring["size"]:
            return None
        start = address - base
        return self._cstring_data[start:self._cstring_data.index(b"\0", start)].decode("latin1")

    def references(self, stub):
        """代码里 adrp + add/ldr/str 解出的绝对地址（按地址排序去重）。kext 的数据对象就是从这些地址起算。"""
        return sorted({t for t, _, _, _ in self.adrp_uses(stub)})

    def adrp_uses(self, stub, window=8):
        """[(目标地址, 种类, 使用指令下标, adrp 指令下标)]。从每条 adrp 起往后看 window 条，直到分支/ret/同寄存器被重写：
        add Rd,R,#imm → 'add'；ldr Xt,[R,#imm]（64 位）→ 'ldr'；其它按立即数的 ldr/str → 'mem'。
        链接器优化后 adrp 与使用之间常夹着 nop 或无关指令（如 str w8,[x0,#0xb0]）。"""
        raw = self.code(stub)
        words = np.frombuffer(raw[:len(raw) // 4 * 4], dtype="<u4")
        out = []
        n = len(words)
        for i in map(int, np.nonzero((words & 0x9f000000) == 0x90000000)[0]):
            first = int(words[i])
            register = first & 31
            page = isa.adr_target(first, stub.code + i * 4)
            for j in range(i + 1, min(i + 1 + window, n)):
                w = int(words[j])
                if w == 0xd503201f:
                    continue
                if (w & 0x7c000000) == 0x14000000 or (w & 0xfffffc1f) in (0xd65f0000, 0xd61f0000, 0xd63f0000):   # b/bl/ret/br/blr
                    break
                if (w & 0x9f000000) == 0x90000000 and (w & 31) == register:                                     # 同寄存器又 adrp
                    break
                if ((w >> 5) & 31) != register:
                    if (w & 31) == register and (((w >> 25) & 7) in (4, 5) or (w & 0x0e000000) == 0x0a000000      # 别的指令把这个寄存器改写了（数据处理/加载进来）：后面的 ldr 用的是新值，不是页地址
                                                 or ((w & 0x3b000000) == 0x39000000 and (w >> 22) & 1 and not (w >> 26) & 1)
                                                 or ((w & 0x3b200000) == 0x38000000 and (w >> 22) & 1 and not (w >> 26) & 1)):
                        break
                    continue
                if (w & 0xff800000) == 0x91000000:                                                              # add Rd, R, #imm
                    out.append((page + ((w >> 10) & 0xfff), "add", j, i))
                    if (w & 31) == register:
                        break
                elif (w & 0x3b000000) == 0x39000000:                                                            # ldr/str 无符号立即数
                    scale = w >> 30
                    if (w >> 26) & 1 and (w >> 23) & 1:
                        scale = 4
                    kind = "ldr" if (w & 0xffc00000) == 0xf9400000 else "mem"
                    out.append((page + (((w >> 10) & 0xfff) << scale), kind, j, i))
                    if kind == "ldr" and (w & 31) == register:
                        break
        return out

    def pointer_slots(self):
        """内核里所有带链式重定位的指针槽地址（__TEXT.__thread_starts 给出各条链的起点，
        每个槽的 51–61 位是到下一个槽的距离，单位 4 字节；0 结束）。数据块搬迁时按它精确找出要改写的指针。"""
        if getattr(self, "_pointers", None) is None:
            kernel = self.k
            sec = next(x for s in kernel.segs if s["name"] == "__TEXT" for x in s["sections"] if x["name"] == "__thread_starts")
            starts = struct.unpack(f"<{sec['size'] // 4}I", kernel.read(sec["addr"], sec["size"]))
            base = next(s["vm"] for s in kernel.segs if s["name"] == "__TEXT")
            slots = set()
            for offset in starts[1:]:
                address = base + offset
                while True:
                    slots.add(address)
                    step = (struct.unpack("<Q", kernel.read(address, 8))[0] >> 51) & 0x7ff
                    if not step:
                        break
                    address += step * 4
            self._pointers = slots
        return self._pointers

    def strings(self, stub):
        return {s for s in map(self.cstring, self.references(stub)) if s}
