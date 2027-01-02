"""把一段 ARM64 代码搬到新地址：按控制流跟踪 adrp 的使用者，改写 adrp/add/ldr、adr、字面量 ldr 和各种跳转。

只管地址，不管 ABI（字段偏移、虚表槽位）。目标地址由调用方的 remap(旧地址) 给出，解析不了的地址让 remap 抛错，
不许猜。遇到认不出的 adrp 用法、多目标页冲突、立即数越界都直接抛 ValueError。
"""
import atexit
import hashlib
import marshal
import os
import struct
from pathlib import Path

import capstone
import numpy as np
from capstone import Cs, CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN
from capstone.arm64 import ARM64_OP_IMM, ARM64_OP_MEM, ARM64_OP_REG

from patches.lib.parallel import Task

from .isa import adrp, encode_pc, set_adr

MASK = (1 << 64) - 1


def instructions(data, va):
    md = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)
    md.detail = True
    # capstone 4 does not decode ARM64 UDF; keep walking padding/data words so
    # callers still see one entry per word, as with capstone 5 on macOS.
    md.skipdata = True
    out = list(md.disasm(data, va))
    if sum(x.size for x in out) != len(data):
        raise ValueError(f'incomplete ARM64 disassembly at {va:#x}')
    return out


def register(x, number):
    name = x.reg_name(number)
    return 'x' + name[1:] if name.startswith('w') else name


def _is_prologue(x):
    s = x.op_str.replace(' ', '')
    return (x.mnemonic == 'pacibsp'
            or (x.mnemonic == 'sub' and s.startswith('sp,sp,#'))
            or (x.mnemonic == 'stp' and s.endswith('!') and ',[sp,#-' in s))


class _Word:
    """一个指令字的反汇编结论。与地址无关，全进程按字缓存（同一个字在一段代码里平均出现七八次）；PC 相对的立即数存成相对本条的偏移。"""
    __slots__ = ('mnemonic', 'kind', 'offset', 'size', 'reads', 'defined', 'first', 'add', 'memory', 'copy', 'prologue', 'rd', 'touched', 'numbers')

    def __init__(self, x, word):
        self.mnemonic, self.size, self.kind, self.offset = x.mnemonic, x.size, None, None
        self.prologue, self.numbers = _is_prologue(x), 0
        if x.mnemonic.startswith('.'):                       # capstone 不认的字：参与 adrp 流时照旧抛错
            self.kind = 'data'
            return
        yo, here = x.operands, x.address
        # Capstone marks some ARM64 shift aliases as reading their destination.
        # Use explicit architectural operands rather than that alias metadata.
        no_destination = (x.mnemonic.startswith(('str', 'stur', 'stp', 'stnp', 'b.')) or
                          x.mnemonic in ('cmp', 'cmn', 'tst', 'ccmp', 'ccmn', 'cbz', 'cbnz',
                                         'tbz', 'tbnz', 'ret', 'br', 'blr', 'b', 'bl'))
        for op in yo:                                        # 用到的寄存器号（位图，整数和向量寄存器都算）
            regs = (op.reg,) if op.type == ARM64_OP_REG else (op.mem.base, op.mem.index) if op.type == ARM64_OP_MEM else ()
            for name in (x.reg_name(r) for r in regs if r):
                if name[0] in 'xwbhsdqv' and name[1:].isdigit():
                    self.numbers |= 1 << int(name[1:])
        read_names, defined = set(), set()
        for oi, op in enumerate(yo):
            if op.type == ARM64_OP_REG:
                rname = register(x, op.reg)
                if op.access & 2 and not no_destination:
                    defined.add(rname)
                if oi > 0 or no_destination or x.mnemonic in ('movk', 'bfi', 'bfxil'):
                    if op.access & 1 or no_destination:
                        read_names.add(rname)
            elif op.type == ARM64_OP_MEM:
                read_names.add(register(x, op.mem.base))
                if op.mem.index:
                    read_names.add(register(x, op.mem.index))
                if x.writeback:
                    defined.add(register(x, op.mem.base))
        self.reads, self.defined = read_names, defined
        self.copy = ((register(x, yo[1].reg), register(x, yo[0].reg))
                     if x.mnemonic == 'mov' and len(yo) == 2 and yo[1].type == ARM64_OP_REG else None)
        self.first = None                                    # capstone 没把这些指令的目的寄存器标成写，补上
        if x.mnemonic in ('umov', 'smov', 'fmov', 'mov', 'mrs', 'cset', 'csinc', 'csinv', 'csneg', 'cnt', 'rbit', 'clz') \
                and yo and yo[0].type == ARM64_OP_REG and not yo[0].reg == 0:
            first = register(x, yo[0].reg)
            if first.startswith(('x', 'w')):
                self.first = first
        self.touched = read_names | defined | {self.first}
        self.add = ((register(x, yo[1].reg), yo[2].imm)
                    if x.mnemonic == 'add' and len(yo) == 3 and yo[2].type == ARM64_OP_IMM else None)
        self.memory = ((register(x, yo[1].mem.base), yo[1].mem.index, yo[1].mem.disp)
                       if (word & 0x3b000000) == 0x39000000 and len(yo) >= 2 and yo[1].type == ARM64_OP_MEM else None)
        if x.mnemonic == 'adrp':
            self.kind, self.offset, self.rd = 'adrp', yo[1].imm - (here & ~0xfff), register(x, yo[0].reg)
        elif x.mnemonic == 'adr':
            self.kind, self.offset = 'adr', yo[1].imm - here
        elif x.mnemonic in ('b', 'bl') or x.mnemonic.startswith('b.') or x.mnemonic in ('cbz', 'cbnz', 'tbz', 'tbnz'):
            self.kind, self.offset = 'branch', yo[-1].imm - here
        elif x.mnemonic.startswith('ldr') and len(yo) > 1 and yo[1].type == ARM64_OP_IMM:
            self.kind, self.offset = 'literal', yo[1].imm - here

    def follow(self, i, count):
        """第 i 条之后可能执行的下标，次序同 successors。"""
        if self.mnemonic in ('ret', 'br'):
            return ()
        at = i + self.offset // 4 if self.kind == 'branch' and self.mnemonic != 'bl' else -1
        if self.mnemonic == 'b':
            return (at,) if 0 <= at < count else ()
        after = (i + 1,) if i + 1 < count else ()
        return after + (at,) if 0 <= at < count else after


_WORDS = {}
_KEPT = None                                                 # 以前的运行存下的结论 {字: 各字段}
_STORE = Path(__file__).parents[3] / 'ipsw/cache/derived' / f'words-{hashlib.sha1(Path(__file__).read_bytes() + str(capstone.cs_version()).encode()).hexdigest()[:12]}.bin'


def warm():
    """以前存下的结论读进来。要开很多子进程时先在父进程里读好，它们直接继承。"""
    global _KEPT
    if _KEPT is None:
        try:
            _KEPT = marshal.loads(_STORE.read_bytes())
        except (OSError, ValueError, EOFError, TypeError):
            _KEPT = {}


_AHEAD = []                                                  # ahead 开的任务


def ahead(chunks):
    """这些代码里的字开几个子进程先反汇编，settle 收回来。"""
    warm()
    fresh = np.unique(np.concatenate([np.frombuffer(raw[:len(raw) // 4 * 4], '<u4') for raw in chunks])).tolist()
    fresh = [w for w in fresh if w not in _KEPT]
    if len(fresh) < 4096:
        return

    def rows(some):
        _lookup(some)
        return marshal.dumps({w: _row(_WORDS[w]) for w in some})
    size = len(fresh) // 6 + 1
    for i in range(0, len(fresh), size):
        task = Task()
        task.start(lambda some=fresh[i:i + size]: rows(some))
        _AHEAD.append(task)


def settle():
    if not _AHEAD:
        return
    while _AHEAD:
        _KEPT.update(marshal.loads(_AHEAD.pop().result()))
    Task().start(lambda: _save(os.getpid(), 0))


def _row(x):
    if x.kind == 'data':
        return tuple(getattr(x, n, None) for n in _Word.__slots__)
    return (x.mnemonic, x.kind, x.offset, x.size, x.reads, x.defined, x.first, x.add, x.memory, x.copy, x.prologue, getattr(x, 'rd', None), x.touched, x.numbers)


def _lookup(fresh):
    """这些字的结论放进 _WORDS：先用以前存下的，剩下的反汇编。"""
    if _KEPT is None:
        warm()
        if len(fresh) > 256:                                 # 整个 kext 级别的活才值得存
            atexit.register(_save, os.getpid(), len(_KEPT))
    unknown = []
    for w in fresh:
        known = _KEPT.get(w)
        if known is None:
            unknown.append(w)
            continue
        x = _WORDS[w] = _Word.__new__(_Word)
        (x.mnemonic, x.kind, x.offset, x.size, x.reads, x.defined, x.first, x.add, x.memory, x.copy, x.prologue, x.rd, x.touched, x.numbers) = known
    if unknown:
        base = 1 << 40                                       # 离 0 远一点，负偏移也不绕回
        for w, x in zip(unknown, instructions(struct.pack(f'<{len(unknown)}I', *unknown), base)):
            _WORDS[w] = _Word(x, w)


def _save(pid, before):
    if pid != os.getpid():
        return
    rows = _KEPT | {w: _row(x) for w, x in _WORDS.items()}
    if len(rows) <= before or not _STORE.parent.is_dir():
        return
    for old in _STORE.parent.glob('words-*.bin'):
        if old != _STORE:
            old.unlink(missing_ok=True)
    part = _STORE.with_suffix(f'.{pid}')
    part.write_bytes(marshal.dumps(rows))
    part.replace(_STORE)


def numbers(words):
    """每个字用到哪些号的寄存器：位图数组。"""
    unique, back = np.unique(words, return_inverse=True)
    fresh = [w for w in unique.tolist() if w not in _WORDS and w not in (_KEPT or ())]
    if fresh:
        _lookup(fresh)
    at = _Word.__slots__.index('numbers')
    return np.array([_WORDS[w].numbers if w in _WORDS else _KEPT[w][at] for w in unique.tolist()], np.uint32)[back]


_CLOBBERED = frozenset(f'x{r}' for r in range(19))
_SAVED = frozenset(f'x{r}' for r in range(19, 29))
_ARGUMENTS = frozenset(f'x{r}' for r in range(9))


def _decode(data, va):
    """每个指令字的 _Word，与 data 逐字对应。"""
    if len(data) % 4:
        raise ValueError(f'incomplete ARM64 disassembly at {va:#x}')
    words = np.frombuffer(data, '<u4')
    unique, back = np.unique(words, return_inverse=True)
    fresh = [w for w in unique.tolist() if w not in _WORDS]
    if fresh:
        _lookup(fresh)
    known = [_WORDS[w] for w in unique.tolist()]
    return words.tolist(), [known[k] for k in back.tolist()]


def _text(word, address):
    x, = instructions(struct.pack('<I', word), address)
    return x.op_str


def page_uses(words, ins, origin, address_of, follow):
    """沿控制流跟踪第 origin 条 adrp 的寄存器（含 mov 别名），返回每处使用 (下标, 'add'/'memory', 旧目标, 缩放)。

    address_of(下标) 是指令原地址，follow(下标) 是之后可能执行的下标。认不出的用法抛错。
    """
    x, address = ins[origin], address_of(origin)
    page = ((address & ~0xfff) + x.offset) & MASK
    uses, seen = [], set()
    pending = [(i, frozenset([x.rd])) for i in follow(origin)]
    while pending:
        i, aliases = pending.pop()
        if not aliases or (i, aliases) in seen:
            continue
        seen.add((i, aliases))
        y = ins[i]
        if y.kind == 'data':
            raise ValueError(f'undecodable instruction in ADRP flow at {address_of(i):#x}')
        after = follow(i)
        call = y.mnemonic in ('bl', 'blr')
        if call or not aliases.isdisjoint(y.touched):
            aliases = set(aliases)
            handled, preserve, word = False, None, words[i]
            if y.add and y.add[0] in aliases:
                if (word >> 22) & 1:
                    raise ValueError('shifted ADRP ADD consumer')
                uses.append((i, 'add', page + y.add[1], 1))
                handled = True
            elif y.memory and y.memory[0] in aliases:
                if y.memory[1]:
                    raise ValueError('indexed ADRP memory consumer')
                scale = 16 if ((word >> 26) & 1 and (word >> 23) & 1) else 1 << ((word >> 30) & 3)
                uses.append((i, 'memory', page + y.memory[2], scale))
                handled = True
            elif y.copy and y.copy[0] in aliases:
                preserve = y.copy[1]
                handled = True
            if y.reads & aliases and not handled:
                raise ValueError(f'unsupported ADRP use at {address_of(i):#x}: {y.mnemonic} {_text(word, address_of(i))}')
            aliases.difference_update(y.defined)
            aliases.discard(y.first)
            if preserve:
                aliases.add(preserve)
            if call:
                aliases.difference_update(_CLOBBERED)
                # bl 后紧跟下一个函数的序言：被调者不返回（__stack_chk_fail/panic），别名流到此为止
                if i + 1 < len(ins) and ins[i + 1].prologue:
                    continue
            aliases = frozenset(aliases)
        if y.mnemonic == 'b' and after and ins[after[0]].prologue:
            # 尾调用：被调者只按 ABI 读参数寄存器，序言里保存 x19+ 不算使用
            aliases &= _ARGUMENTS
        pending.extend([(n, aliases) for n in after])
        if y.mnemonic == 'br' and x.rd in aliases and x.rd in _SAVED and _sole_definition(ins, origin):
            # switch 的跳转表：页寄存器在各分支里接着用，漏掉的话它们还按旧偏移取，读到别人的数据
            pending.extend([(n, frozenset([x.rd])) for n in _cases(ins, i)])
    return uses


def _sole_definition(ins, origin):
    """这条 adrp 的寄存器在本函数余下部分里只被栈恢复改写过：任何分支里它都还是这个页。"""
    for y in ins[origin + 1:]:
        if y.prologue:
            return True
        if ins[origin].rd in y.defined and y.mnemonic != 'ldp':
            return False
    return True


def _cases(ins, at):
    """ins[at] 这条 br 是跳转表的话，给出各分支可能的起点（表基址起、到下一个函数前的每个基本块）；不是就没有。"""
    base = next((j + ins[j].offset // 4 for j in range(at - 1, max(at - 5, -1), -1) if ins[j].kind == 'adr'), None)
    if base is None or not at < base < len(ins):
        return
    for i in range(base, len(ins)):
        if ins[i].prologue:
            return
        if i == base or ins[i - 1].mnemonic in ('b', 'br', 'ret', 'retab'):
            yield i


def set_low(word, target, base_page, scale):
    """改 add / ldr / str 的页内偏移。"""
    if (target - base_page) % scale:
        raise ValueError(f'目标 {target:#x} 没按 {scale} 对齐')
    return (word & ~(0xfff << 10)) | (((target - base_page) // scale) << 10)


def branch_field(x):
    """跳转立即数的 (位宽, 起始位)。"""
    return (26, 0) if x.mnemonic in ('b', 'bl') else ((14, 5) if x.mnemonic in ('tbz', 'tbnz') else (19, 5))


def relocate_code(data, va, remap, adr_far=None, conflicts=None):
    """搬一整段连续代码，返回 (新字节, 引用表)。每条 adrp 的使用者必须能共用一个基页。"""
    words, ins = _decode(data, va)
    count = len(ins)
    out = bytearray(data)
    writes = {}
    refs = []

    def write(address, word):
        if address in writes and writes[address] != word:
            raise ValueError(f'conflicting address consumer at {address:#x}')
        writes[address] = word
        struct.pack_into('<I', out, address - va, word)

    for origin, x in enumerate(ins):
        if x.kind is None or x.kind == 'data':
            continue
        word, address = words[origin], va + 4 * origin
        pc = remap(address)
        if x.kind == 'adrp':
            ref_start = len(refs)
            consumers = []                     # (地址, 原指令字, 目标, 缩放)：等基页定了再统一写
            for i, kind, old_target, scale in page_uses(words, ins, origin, lambda i: va + 4 * i,
                                                        lambda i: ins[i].follow(i, count)):
                target = remap(old_target)
                if target % scale:
                    raise ValueError(f'ADRP memory consumer alignment: {va + 4 * i:#x} {ins[i].mnemonic} '
                                     f'{_text(words[i], va + 4 * i)} 旧目标 {old_target:#x} 新目标 {target:#x} 缩放 {scale}')
                consumers.append((va + 4 * i, words[i], target, scale))
                refs.append(dict(kind='adrp/' + kind, pc=va + 4 * i, old=old_target, new=target))
            pages = {target & ~0xfff for _, _, target, _ in consumers}
            base_page = None
            if len(pages) == 1:
                base_page = next(iter(pages))
            else:
                # 目标落在多个页：挑一个基页，让所有使用者的页内偏移都编得下（add 到 0xfff，ldr/str 到 0xfff*缩放）
                for cand in sorted(pages):
                    if all(0 <= t - cand <= 0xfff * sc and (t - cand) % sc == 0 for _, _, t, sc in consumers):
                        base_page = cand
                        break
            if base_page is None and conflicts is not None:
                conflicts.append([r['old'] for r in refs[ref_start:]])      # 试跑：只收集多目标页冲突，不抛错
                continue
            if base_page is None:
                detail = '; '.join(f"{r['kind']}@{r['pc']:#x} {r['old']:#x}->{r['new']:#x}" for r in refs[ref_start:])
                raise ValueError(f'ADRP {address:#x} has {len(pages)} relocated target pages: {detail}')
            for at, yw, target, scale in consumers:
                write(at, set_low(yw, target, base_page, scale))
            write(address, set_adr(word, pc, base_page))
        elif x.kind == 'adr':
            old_target = (address + x.offset) & MASK
            target = remap(old_target)
            if adr_far is not None and not -(1 << 20) <= target - pc < (1 << 20):
                # 目标太远：改成 ldr xN,<字面量池>（池在同一段代码尾部，adr_far 负责分配并登记 KASLR）
                write(address, adr_far(address, pc, target, word & 31))
                refs.append(dict(kind='adr-literal', pc=address, old=old_target, new=target))
                continue
            write(address, set_adr(word, pc, target))
            refs.append(dict(kind='adr', pc=address, old=old_target, new=target))
        elif x.kind == 'branch':
            old_target = (address + x.offset) & MASK
            target = remap(old_target)
            write(address, encode_pc(word, pc, target, *branch_field(x)))
            refs.append(dict(kind=x.mnemonic, pc=address, old=old_target, new=target))
        elif x.kind == 'literal':
            # 链接器把 `adrp xN,页; ldr xN,[xN,偏移]` 优化成 `nop; ldr xN,<字面量>`：把 nop 还原成 adrp，ldr 改回页内偏移形式。
            before = words[origin - 1] if origin else None
            width = (word >> 30) & 3
            if x.mnemonic != 'ldr' or before != 0xD503201F or (word >> 26) & 1 or width not in (0, 1):
                raise ValueError('literal LDR requires explicit relocation')
            old_target = (address + x.offset) & MASK
            target = remap(old_target)
            size = 4 if width == 0 else 8
            if target % size:
                raise ValueError(f'literal LDR target alignment: {target:#x}')
            rt = word & 0x1f
            write(address - 4, adrp(pc - 4, target, rt))
            write(address, (0xB9400000 if size == 4 else 0xF9400000) | (((target & 0xfff) // size) << 10) | (rt << 5) | rt)
            refs.append(dict(kind='ldr-literal', pc=address, old=old_target, new=target))
    return bytes(out), refs
