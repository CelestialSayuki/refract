"""20M73 的新式 SKS 请求 → 12 v0（sks_rpc.S，代码与 15 的 sep_rpc.S 同构）。

新式编码器与 19H422 逐条相同（只差 GOT/数据偏移和日志行号），在 MODERN 各入口跳到包装。20M73 删掉了文件密钥和
SKS61 的 v0 编码器：把 19H422 的搬到包装后面，函数外引用按同操作的 15/16 函数对（ALIGN）对应。
在 tvOS 地址上运行，要排在 kc_expand 之前。
"""
import difflib
import struct
from pathlib import Path

import capstone

from core import firmware
from core.assembly import assemble_labels
from patches.lib.kernel.cave import allocate_prelink
from patches.lib.kernel.image import Editor, Kernel, write_output
from patches.lib.epitaxy import isa
from patches.lib.epitaxy.relocate import relocate_code
from patches.lib.kernel.step import KernelStep

DONOR = "j96-19H422/kernel.raw"
MASK = (1 << 64) - 1

# 新式编码器：(入口, 原始前 16 字节)
MODERN = dict(
    media_create_v1=(0xfffffff006699d5c, "ff0304d1fc6f0aa9fa670ba9f85f0ca9"),
    media_unwrap_v1=(0xfffffff00669a1b8, "ff4304d1fc6f0ba9fa670ca9f85f0da9"),
    file_op_v1=(0xfffffff006695e38, "ffc305d1fc6f11a9fa6712a9f85f13a9"),
    file_op_v2=(0xfffffff006696068, "ff0306d1fc6f12a9fa6713a9f85f14a9"),
    file_unwrap_v2=(0xfffffff006696afc, "ff8306d1fc6f14a9fa6715a9f85f16a9"),
    file_wrap_v3=(0xfffffff00669688c, "ff4307d1fc6f17a9fa6718a9f85f19a9"),
    sks61_v1=(0xfffffff00669a714, "ff8303d1fa6709a9f85f0aa9f6570ba9"),
    backup_rewrap_v1=(0xfffffff006698388, "ffc304d1fc6f0da9fa670ea9f85f0fa9"))
# 20M73 还保留的 v0 编码器
V0 = dict(media_create=0xfffffff006699b04, media_unwrap=0xfffffff006699fc4, backup_rewrap=0xfffffff0066981f0)
TAIL = ("sks61_v1", "device_state_v1")      # 参数都在寄存器里，直接跳到 v0
# 要从 19H422 J96 搬来的 v0 编码器 [起, 止)
V0_DONOR = dict(file_op=(0xfffffff0065f966c, 0xfffffff0065f9898), file_wrap=(0xfffffff0065fa2ec, 0xfffffff0065fa4bc),
                sks61=(0xfffffff0065ffa6c, 0xfffffff0065ffbd0), file_unwrap=(0xfffffff0065fa8d8, 0xfffffff0065fab9c))
# 同操作的 19H422 / 20M73 函数，用来对应函数外引用
ALIGN = (((0xfffffff0065f9898, 0xfffffff0065f9ac8), (0xfffffff006695e38, 0xfffffff006696068)),   # file_op v1
         ((0xfffffff0065f9ac8, 0xfffffff0065f9da0), (0xfffffff006696068, 0xfffffff006696340)),   # file_op v2
         ((0xfffffff0065fae6c, 0xfffffff0065fb200), (0xfffffff006696afc, 0xfffffff006696edc)),   # file_unwrap v2
         ((0xfffffff0065fa6a8, 0xfffffff0065fa8d8), (0xfffffff00669688c, 0xfffffff006696afc)),   # file_wrap v2 / 合并版
         ((0xfffffff0065ffbd0, 0xfffffff0065ffd4c), (0xfffffff00669a714, 0xfffffff00669a890)))   # SKS61 v1


def _refs(kernel, lo, hi):
    """函数外引用按出现顺序：('b', 目标) / ('d', adrp 页 + 消费者偏移)。"""
    md = capstone.Cs(capstone.CS_ARCH_ARM64, capstone.CS_MODE_ARM)
    md.detail = True
    out, pages = [], {}
    for i in md.disasm(kernel.read(lo, hi - lo), lo):
        ops = i.operands
        if i.mnemonic in ("b", "bl") and not lo <= ops[0].imm & MASK < hi:
            out.append(("b", ops[0].imm & MASK))
        elif i.mnemonic == "adrp":
            pages[ops[0].reg] = ops[1].imm & MASK
        elif i.mnemonic == "add" and len(ops) == 3 and ops[1].reg in pages and ops[2].type == capstone.CS_OP_IMM:
            out.append(("d", pages.pop(ops[1].reg) + ops[2].imm))
        elif len(ops) >= 2 and ops[-1].type == capstone.CS_OP_MEM and ops[-1].mem.base in pages:
            out.append(("d", pages.pop(ops[-1].mem.base) + ops[-1].mem.disp))
    return out


def donor_map(donor, kernel, align=ALIGN):
    """19H422 外部地址 -> 20M73：同操作的函数对按引用序列对齐，只收唯一对应。"""
    votes = {}
    for old, new in align:
        a, b = _refs(donor, *old), _refs(kernel, *new)
        sm = difflib.SequenceMatcher(None, [x[0] for x in a], [x[0] for x in b], autojunk=False)
        for tag, i1, i2, j1, j2 in sm.get_opcodes():
            if tag == "equal" or (tag == "replace" and i2 - i1 == j2 - j1):
                for x, y in zip(a[i1:i2], b[j1:j2]):
                    if x[0] == y[0]:
                        votes.setdefault(x[1], set()).add(y[1])
    return {k: v.pop() for k, v in votes.items() if len(v) == 1}


def _pass_size(kernel, code, at, op_table):
    """17 的打包函数断言请求大小（x3），15 的编码器不传：唯一一处 blr xN 改成 bl 末尾的 mov w3, #大小; br xN。"""
    words = list(struct.unpack(f"<{len(code) // 4}I", code))
    call, = [i for i, w in enumerate(words) if w & 0xfffffc1f == 0xd63f0000]
    op = next(w >> 5 & 0xffff for w in reversed(words[:call]) if w & 0xffe0001f == 0x52800001)      # mov w1, #操作号
    number, size = struct.unpack("<II", kernel.read(op_table + 0x50 * op, 8))
    if number != op:
        raise ValueError(f"SKS 操作表第 {op:#x} 项不对")
    words += [0x52800003 | size << 5, words[call] & ~0x00200000]
    words[call] = isa.bl(at + 4 * call, at + len(code))
    return struct.pack(f"<{len(words)}I", *words)


def build(input_path, output_dir, modern=MODERN, stock_v0=V0, align=ALIGN, defines=None, source=None,
          moved=V0_DONOR, op_table=None):
    """默认值是 20M73；别的内核传自己的地址表（17 见 system/ios17/kc/sks_rpc.py，J81 见 device/t7001/kc/sks_rpc.py）。"""
    ed = Editor(Kernel(input_path))
    for name, (address, stock) in modern.items():
        if ed.kernel.read(address, 16).hex() != stock:
            raise ValueError(f"SKS 新式编码器入口不是原版：{name}")
    code, labels = assemble_labels(source or Path(__file__).with_suffix(".S"), output_dir, defines)
    donor = Kernel(firmware.get(DONOR))
    base = allocate_prelink(ed.kernel, len(code) + sum(hi - lo + (8 if op_table else 0) for lo, hi in moved.values()))
    mapping, v0 = donor_map(donor, ed.kernel, align), dict(stock_v0)
    for op, (lo, hi) in moved.items():
        v0[op] = at = base + len(code)
        body, _ = relocate_code(donor.read(lo, hi - lo), lo, lambda va: at + va - lo if lo <= va < hi else mapping[va])
        code += _pass_size(ed.kernel, body, at, op_table) if op_table else body
    for name in modern:
        isa.fix(code, labels, "call_" + name, base, v0[name.rsplit("_", 1)[0]], isa.b if name in TAIL else isa.bl)
    ed.place(base, code)
    for name, (address, stock) in modern.items():
        ed.write(address, bytes.fromhex(stock)[:4], isa.b(address, base + labels[name]))
    return dict(caves=ed.caves, output_kernel=write_output(output_dir, "kc.sks_rpc.raw", ed.data))


class SksRpc(KernelStep):
    id = "kc.sks_rpc"
    requires = ("kc.base", "kc.legacy_sep")
    after = ("kc.rtbuddy_legacy", "kc.boot_volumes")
    note = "新式 SKS → 12 v0 封装"

    def build(self, ctx, source, work):
        return build(source, work)
