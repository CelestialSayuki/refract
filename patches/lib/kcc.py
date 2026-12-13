"""把一小段 C/汇编编进内核：clang 出 AArch64 ELF 目标文件，这里按固定地址链接。

代码（.text/.rodata）放到 code_base，可写数据（.data/.bss）放到 data_base；内核函数与数据用
symbols 给绝对地址。只接受 PC 相对的重定位（bl/b、adrp+add/ldr/str、条件分支等）：它们和内核一起
滑动，KASLR 后仍然正确；出现绝对指针（ABS64/ABS32）就报错，因为没有地方给它们登记滑动修正。
可写区不在内核文件里，开机内容不保证，所以可写段必须全零（等同 bss），初值由代码在运行时写入。
"""
import struct
from pathlib import Path

from core.tools import run

CFLAGS = ["-target", "aarch64-none-elf", "-march=armv8-a", "-mgeneral-regs-only", "-O2",
          "-ffreestanding", "-fno-pic", "-mcmodel=small", "-fno-stack-protector", "-fno-jump-tables",
          "-fno-common", "-fno-asynchronous-unwind-tables", "-fno-exceptions", "-fno-unwind-tables",
          "-Wall", "-Werror", "-Wno-unused-function"]

SHF_WRITE, SHF_ALLOC = 1, 2
SHT_SYMTAB, SHT_RELA, SHT_NOBITS = 2, 4, 8
# PC 相对重定位
R_PREL64, R_PREL32 = 260, 261
R_LD_PREL_LO19, R_ADR_PREL_LO21, R_ADR_PREL_PG_HI21 = 273, 274, 275
R_ADD_ABS_LO12_NC, R_LDST8, R_TSTBR14, R_CONDBR19 = 277, 278, 279, 280
R_JUMP26, R_CALL26, R_LDST16, R_LDST32, R_LDST64, R_LDST128 = 282, 283, 284, 285, 286, 299
LO12_SHIFT = {R_ADD_ABS_LO12_NC: 0, R_LDST8: 0, R_LDST16: 1, R_LDST32: 2, R_LDST64: 3, R_LDST128: 4}


def _compiler():
    from core.assembly import _compiler as cc
    return cc()


class Obj:
    def __init__(self, path):
        d = self.data = Path(path).read_bytes()
        shoff, = struct.unpack_from("<Q", d, 0x28)
        shentsize, shnum, shstrndx = struct.unpack_from("<HHH", d, 0x3a)
        self.sh = [dict(zip(("name", "type", "flags", "addr", "off", "size", "link", "info", "align", "entsize"),
                            struct.unpack_from("<IIQQQQIIQQ", d, shoff + i * shentsize))) for i in range(shnum)]
        names = self.sh[shstrndx]
        for s in self.sh:
            s["sname"] = d[names["off"] + s["name"]:].split(b"\0")[0].decode()
        symtab = next(s for s in self.sh if s["type"] == SHT_SYMTAB)
        strtab = self.sh[symtab["link"]]
        self.syms = []
        for off in range(symtab["off"], symtab["off"] + symtab["size"], 24):
            name, info, other, shndx, value, size = struct.unpack_from("<IBBHQQ", d, off)
            self.syms.append(dict(name=d[strtab["off"] + name:].split(b"\0")[0].decode(),
                                  bind=info >> 4, type=info & 15, shndx=shndx, value=value))


def compile_sources(sources, work, defines=None, cflags=(), fp=False):
    """fp=True 时去掉 -mgeneral-regs-only（调用方须保证所在上下文能用浮点寄存器）。"""
    base = [f for f in CFLAGS if not (fp and f == "-mgeneral-regs-only")]
    work = Path(work)
    work.mkdir(parents=True, exist_ok=True)
    flags = [f"-D{k}" if v is None else f"-D{k}={v}" for k, v in (defines or {}).items()]
    objs = []
    for src in map(Path, sources):
        out = work / (src.name + ".o")
        lang = ["-x", "assembler-with-cpp"] if src.suffix == ".S" else []
        run([_compiler(), *base, *cflags, *flags, *lang, "-c", str(src), "-o", str(out)])
        objs.append(Obj(out))
    return objs


def _patch(buf, at, pc, target, rtype):
    word = struct.unpack_from("<I", buf, at)[0] if rtype not in (R_PREL64,) else None
    delta = target - pc
    if rtype in (R_CALL26, R_JUMP26):
        if delta % 4 or not -(1 << 27) <= delta < (1 << 27):
            raise ValueError(f"branch out of range {pc:#x}->{target:#x}")
        word = (word & 0xfc000000) | ((delta >> 2) & 0x3ffffff)
    elif rtype == R_CONDBR19 or rtype == R_LD_PREL_LO19:
        if not -(1 << 20) <= delta < (1 << 20):
            raise ValueError(f"cond branch out of range {pc:#x}->{target:#x}")
        word = (word & 0xff00001f) | (((delta >> 2) & 0x7ffff) << 5)
    elif rtype == R_TSTBR14:
        if not -(1 << 15) <= delta < (1 << 15):
            raise ValueError(f"tbz out of range {pc:#x}->{target:#x}")
        word = (word & 0xfff8001f) | (((delta >> 2) & 0x3fff) << 5)
    elif rtype == R_ADR_PREL_LO21:
        if not -(1 << 20) <= delta < (1 << 20):
            raise ValueError(f"adr out of range {pc:#x}->{target:#x}")
        word = (word & 0x9f00001f) | ((delta & 3) << 29) | (((delta >> 2) & 0x7ffff) << 5)
    elif rtype == R_ADR_PREL_PG_HI21:
        pages = ((target & ~0xfff) - (pc & ~0xfff)) >> 12
        if not -(1 << 20) <= pages < (1 << 20):
            raise ValueError(f"adrp out of range {pc:#x}->{target:#x}")
        word = (word & 0x9f00001f) | ((pages & 3) << 29) | (((pages >> 2) & 0x7ffff) << 5)
    elif rtype in LO12_SHIFT:
        lo = target & 0xfff
        shift = LO12_SHIFT[rtype]
        if lo & ((1 << shift) - 1):
            raise ValueError(f"misaligned lo12 {target:#x} for type {rtype}")
        word = (word & 0xffc003ff) | ((lo >> shift) << 10)
    elif rtype == R_PREL32:
        if not -(1 << 31) <= delta < (1 << 31):
            raise ValueError("prel32 out of range")
        struct.pack_into("<i", buf, at, delta)
        return
    elif rtype == R_PREL64:
        struct.pack_into("<q", buf, at, delta)
        return
    else:
        raise ValueError(f"不支持的重定位类型 {rtype}（绝对指针无法随 KASLR 修正）")
    struct.pack_into("<I", buf, at, word)


def link(objs, code_base, data_base, symbols):
    """返回 (code, data_size, labels)；labels 是所有全局/局部符号的绝对地址。"""
    code, data_size = bytearray(), 0
    place = {}                                          # (obj idx, sec idx) -> addr
    for oi, o in enumerate(objs):
        for si, s in enumerate(o.sh):
            if not s["flags"] & SHF_ALLOC or s["size"] == 0:
                continue
            align = max(s["align"], 1)
            if s["flags"] & SHF_WRITE:
                if s["type"] != SHT_NOBITS and any(o.data[s["off"]:s["off"] + s["size"]]):
                    raise ValueError(f"可写段 {s['sname']} 有非零初值（可写区开机内容不保证）")
                data_size = (data_size + align - 1) & ~(align - 1)
                place[oi, si] = data_base + data_size
                data_size += s["size"]
            else:
                while len(code) % align:
                    code.append(0)
                place[oi, si] = code_base + len(code)
                code += o.data[s["off"]:s["off"] + s["size"]]
    labels = {}
    for oi, o in enumerate(objs):
        for sym in o.syms:
            if sym["name"] and 0 < sym["shndx"] < 0xff00 and (oi, sym["shndx"]) in place:
                addr = place[oi, sym["shndx"]] + sym["value"]
                if sym["bind"] == 1 and sym["name"] in labels and labels[sym["name"]] != addr:
                    raise ValueError(f"重复定义 {sym['name']}")
                labels.setdefault(sym["name"], addr)
    for oi, o in enumerate(objs):
        for s in o.sh:
            if s["type"] != SHT_RELA:
                continue
            target_sec = s["info"]
            if (oi, target_sec) not in place:
                continue
            if o.sh[target_sec]["flags"] & SHF_WRITE:
                raise ValueError("可写段里不能有重定位")
            sec_addr = place[oi, target_sec]
            for off in range(s["off"], s["off"] + s["size"], 24):
                r_off, info, addend = struct.unpack_from("<QQq", o.data, off)
                sym = o.syms[info >> 32]
                rtype = info & 0xffffffff
                if sym["shndx"] == 0:
                    if sym["name"] in labels:
                        base = labels[sym["name"]]
                    elif sym["name"] in symbols:
                        base = symbols[sym["name"]]
                    else:
                        raise ValueError(f"未解析的内核符号 {sym['name']}")
                elif sym["type"] == 3:                  # STT_SECTION
                    base = place[oi, sym["shndx"]]
                else:
                    base = place[oi, sym["shndx"]] + sym["value"]
                pc = sec_addr + r_off
                _patch(code, pc - code_base, pc, base + addend, rtype)
    return code, data_size, labels
