"""接口枚举在 13 里中间插了新值：A7 kext 代码里写死的旧编号换成 13 的。

IOMobileFramebuffer 的 RuntimeProperty（亮度、抖动、省电、缓存等开关的编号，两版都有名字表：12 0x74eec20 共 0x64 项，
13 0x6f275d8 共 0x6b 项，按名字对出）。基类按 13 的编号调驱动，也按 13 的编号查名字和类型；不改的话从 0xd 起全部串位，
例如基类要设亮度，驱动当成对比度增强。约定：驱动里传来传去的一律是 13 编号，只在按编号分派的开关前换回旧编号的下标。
"""
from patches.lib.epitaxy.classes import port

F = 0xfffffff000000000


class Enum:
    def __init__(self, name, added, sites, edits=None, switches=()):
        """added：13 新增的编号（13 的编号）。sites：`mov w, #旧编号` 的地址。
        edits：{地址: (原指令, 新指令)}，算术和比较里的编号。
        switches：[(地址, 寄存器, 原减数, 断点)]，`sub w8, w寄存器, #原减数`：断点是开关范围内新增的那个编号。"""
        self.name, self.added, self.sites, self.edits, self.switches = name, added, sites, edits or {}, switches

    def new(self, old):
        for value in self.added:
            old += old >= value
        return old


def _move(word):
    """mov w, #imm 的 (寄存器, 值)：movz 或 orr wzr 两种编码；不是返回 None。"""
    if word & 0xffe00000 == 0x52800000:
        return word & 31, word >> 5 & 0xffff
    if word & 0xffc003e0 == 0x320003e0:                                          # orr wd, wzr, #位模式（32 位）
        turn, ones = word >> 16 & 0x3f, word >> 10 & 0x3f
        size = 32 if ones < 0x20 else 16 if ones < 0x30 else 8 if ones < 0x38 else 4 if ones < 0x3c else 2
        run = (1 << (ones & size - 1) + 1) - 1
        turn &= size - 1
        run = (run >> turn | run << size - turn) & (1 << size) - 1
        return word & 31, sum(run << k for k in range(0, 32, size))
    return None


def edits(bundle, read):
    """{地址: (原指令, 新指令)}。read(地址) → 12 的指令字。"""
    out = {}
    for enum in port.current().ENUMS.get(bundle, ()):
        for site in enum.sites:
            word = read(site | F)
            found = _move(word)
            if found is None or found[1] not in range(256):
                raise ValueError(f"{enum.name} {site:#x}: {word:#x} 不是 mov w, #编号")
            out[site | F] = word, 0x52800000 | enum.new(found[1]) << 5 | found[0]
        out.update({site | F: pair for site, pair in enum.edits.items()})
    return out


def trampolines(bundle):
    """[(地址, 指令)]：开关前算旧下标。新增的编号变成 -1（走默认分支），它之后的减一。"""
    out = []
    for enum in port.current().ENUMS.get(bundle, ()):
        for site, reg, start, gap in enum.switches:
            first = enum.new(start)
            assert gap in enum.added and gap > first
            out.append((site | F, [
                0x51000000 | first << 10 | reg << 5 | 8,          # sub  w8, w<reg>, #first
                0x7100001f | gap << 10 | reg << 5,                # cmp  w<reg>, #gap
                0x1a9f97e9,                                       # cset w9, hi
                0x4b090108,                                       # sub  w8, w8, w9
                0x5a9f1108,                                       # csinv w8, w8, wzr, ne
            ]))
    return out
