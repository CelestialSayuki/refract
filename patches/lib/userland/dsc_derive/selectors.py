"""手工补 selector_loads 没解析的点：在 cache 原代码里回溯寄存器来源（adrp / mov），算出选择子名，
再用最终库里同一条 adrp 的目标页换算成 `ldr x1, [xN, #off]`。"""
import struct

from patches.lib.userland.dsc_derive.toolchain import setup
from patches.lib.epitaxy import isa

setup()
import capstone  # noqa: E402
from runtime_libraries import segments, commands, read_uleb  # noqa: E402

MD = capstone.Cs(capstone.CS_ARCH_ARM64, capstone.CS_MODE_ARM)
MD.detail = True


def _writes(insn):
    return [insn.reg_name(r) for r in insn.regs_access()[1]]


def trace(cache, start, address, register, limit=0x40000):
    """Control-flow-aware reaching definitions of selector-page registers.

    Linear backtraces follow assignments in skipped else blocks. 15 Swift code
    commonly keeps the same selector page in different callee-saved registers
    on the two incoming paths. Accept only a unique, completely resolved origin.
    """
    begin = max(start, address - limit)
    code = list(MD.disasm(cache.read(begin, address - begin), begin))
    instructions = {i.address: i for i in code}
    predecessors = {i.address: [] for i in code}
    predecessors[address] = []
    for insn in code:
        successors = [insn.address + 4]
        if insn.mnemonic == 'b':
            successors = [insn.operands[0].imm]
        elif insn.mnemonic.startswith('b.') or insn.mnemonic in ('cbz', 'cbnz', 'tbz', 'tbnz'):
            successors.append(insn.operands[-1].imm)
        elif insn.mnemonic in ('ret', 'br'):
            successors = []
        for following in successors:
            if following in predecessors:
                predecessors[following].append(insn.address)
    pending = [(p, register, 0) for p in predecessors[address]]
    seen, origins, unknown = set(), set(), False
    while pending:
        point, reg, addend = pending.pop()
        state = point, reg, addend
        if state in seen:
            continue
        seen.add(state)
        if len(seen) > 16384:
            return None
        insn = instructions[point]
        # Recognized writes use explicit destination operands (CMP is not a
        # definition, even with inaccurate Capstone implicit-register metadata).
        writes = _writes(insn) if insn.mnemonic not in ('cmp', 'cmn', 'tst', 'str', 'stur', 'stp') else []
        if reg in writes:
            if insn.mnemonic in ('adrp', 'adr'):
                origins.add((insn.address, insn.operands[1].imm + addend))
                continue
            if insn.mnemonic == 'mov' and insn.operands[1].type == capstone.arm64.ARM64_OP_REG:
                reg = insn.reg_name(insn.operands[1].reg)
            elif insn.mnemonic == 'add' and insn.operands[2].type == capstone.arm64.ARM64_OP_IMM:
                reg = insn.reg_name(insn.operands[1].reg)
                addend += insn.operands[2].imm
            else:
                unknown = True
                continue
        if insn.mnemonic == 'bl' and reg.startswith('x') and reg[1:].isdigit() and int(reg[1:]) <= 18:
            unknown = True
            continue
        parents = predecessors[point]
        if not parents:
            unknown = True
        pending.extend((p, reg, addend) for p in parents)
    values = {value for _, value in origins}
    if unknown or len(values) != 1:
        return None
    return min(origins)


def _tail(data, layout):
    """__TEXT 最后一节之后到段尾的全零空隙：(起, 止)。"""
    text = next(s for s in layout if s['name'] == '__TEXT')
    begin = max(s['vm'] + s['size'] for s in text['sections']) + 15 & ~15
    end = text['vm'] + text['filesize']
    position = text['file'] + begin - text['vm']
    if any(data[position:text['file'] + text['filesize']]):
        raise ValueError(f'__TEXT 段尾 {begin:#x}–{end:#x} 不是全零')
    return begin, end


def resolve(data, cache, library, pending, far=False):
    """far：selref 超出 `ldr` 的 ±1 MiB 时，在 __TEXT 段尾放跳板（adrp / ldr / b 回来），原指令改成跳过去。"""
    data = bytearray(data)
    layout = segments(data)
    room = _tail(data, layout) if far else (0, 0)

    def file_offset(address):
        s = next(s for s in layout if s['vm'] <= address < s['vm'] + s['filesize'])
        return s['file'] + address - s['vm']

    names = {}
    for segment in layout:
        for section in segment['sections']:
            if section['name'] == '__objc_selrefs':
                for slot in range(section['vm'], section['vm'] + section['size'], 8):
                    pointer = struct.unpack_from('<Q', data, file_offset(slot))[0]
                    position = file_offset(pointer)
                    names.setdefault(bytes(data[position:data.index(0, position)]), slot)
    base = cache.images[library].address
    text = next(sec for seg in layout for sec in seg['sections'] if sec['name'] == '__text')
    # Swift async functions in 15 can exceed the old 16-KiB backtrace window.
    # Restrict the longer trace to the actual LC_FUNCTION_STARTS boundary.
    starts = [text['vm']]
    function = next((p for k, p, _ in commands(data) if k == 0x26), None)
    if function is not None:
        off, size = struct.unpack_from('<II', data, function + 8)
        end, address = off + size, 0
        while off < end:
            delta, off = read_uleb(data, off)
            if not delta:
                break
            address += delta
            if text['vm'] <= address < text['vm'] + text['size']:
                starts.append(address)
    starts = sorted(set(starts))
    from bisect import bisect_right
    patches, left = [], []
    for site in pending:
        opcode = struct.unpack_from('<I', data, file_offset(site))[0]
        register = 'x%d' % ((opcode >> 5) & 31)
        found = trace(cache, base + starts[bisect_right(starts, site) - 1], base + site, register)
        if found is None:
            left.append(hex(site))
            continue
        adrp_address, original_page = found
        name = cache.string_at(original_page + ((opcode >> 10) & 4095))
        name = name.rstrip(b'\0') if name else None
        local = adrp_address - base
        if name not in names:
            left.append(hex(site))
            continue
        # 基址寄存器那条 adrp 不一定被提取器改到 selref 页（它可能还服务别的读取），
        # 所以不动它，直接改成 PC 相对的 `ldr xT, <selref>`（±1 MiB）。
        delta = names[name] - site
        if -(1 << 20) <= delta < (1 << 20) and delta % 4 == 0:
            replacement = isa.ldr_literal(site, names[name], opcode & 31)
        elif room[0] + 12 <= room[1]:
            at, slot, rd = room[0], names[name], opcode & 31
            struct.pack_into('<III', data, file_offset(at), isa.adrp(at, slot, rd),
                             0xf9400000 | (slot & 0xfff) >> 3 << 10 | rd << 5 | rd, isa.b(at + 8, site + 4))
            replacement, room = isa.b(site, at), (at + 12, room[1])
        else:
            # 超出 ±1 MiB 时退回原工具的做法：基址寄存器已指向 selref 附近的页才行。
            insn = next(MD.disasm(bytes(data[file_offset(local):file_offset(local) + 4]), local))
            offset = names[name] - insn.operands[1].imm if insn.mnemonic == 'adrp' else -1
            if not (0 <= offset < 32768 and offset % 8 == 0):
                left.append(hex(site))
                continue
            replacement = 0xf9400000 | ((offset // 8) << 10) | (opcode & 1023)
        struct.pack_into('<I', data, file_offset(site), replacement)
        patches.append({'offset': hex(site), 'selector': name.decode(), 'via': hex(local)})
    return data, patches, left


def localize(data):
    """本库自带 __TEXT,__objc_methname（iOS 12 及更早的缓存）时，缓存把取选择子优化成 adrp+add 直接取字符串地址。
    selector_loads 只认后面跟着 bl objc_msgSend 的；尾调用（b）、先存进别的寄存器、跨分支共用一条 adrp 的都会漏，
    独立库里这些字符串没向运行时登记，同名也对不上（unrecognized selector）。
    这里沿控制流跟每条指向 __objc_methname 页的 adrp，把取到选择子的 add 全部改成 PC 相对读 __objc_selrefs。返回 (data, 改了的地址)。"""
    data = bytearray(data)
    layout = segments(data)
    sections = {sec['name']: sec for seg in layout for sec in seg['sections']}
    names = sections.get('__objc_methname')
    if names is None or not names['size'] or '__objc_selrefs' not in sections:
        return data, []

    def file_offset(address):
        s = next(s for s in layout if s['vm'] <= address < s['vm'] + s['filesize'])
        return s['file'] + address - s['vm']

    refs, table = {}, sections['__objc_selrefs']
    for slot in range(table['vm'], table['vm'] + table['size'], 8):
        refs.setdefault(struct.unpack_from('<Q', data, file_offset(slot))[0], slot)
    text = sections['__text']
    count, start = text['size'] // 4, file_offset(text['vm'])
    words = struct.unpack_from(f'<{count}I', data, start)
    low, high = names['vm'], names['vm'] + names['size']

    sites = {}
    for index, word in enumerate(words):
        if word & 0x9f000000 != 0x90000000:
            continue
        address = text['vm'] + 4 * index
        page = isa.adr_target(word, address)
        if not low - 4095 <= page < high:
            continue
        pending, seen = [(index + 1, word & 31)], set()
        while pending:
            at, register = pending.pop()
            while 0 <= at < count and (at, register) not in seen:
                seen.add((at, register))
                w = words[at]
                if w & 0xffc00000 == 0x91000000 and (w >> 5) & 31 == register:
                    target = page + ((w >> 10) & 4095)
                    if low <= target < high:
                        if sites.setdefault(at, target) != target:
                            raise ValueError(f'{text["vm"] + 4 * at:#x}: 两条路径取的不是同一个选择子')
                elif w & 0xffe0ffe0 == 0xaa0003e0 and (w >> 16) & 31 == register and w & 31 != register:
                    pending.append((at + 1, w & 31))
                if w & 0xfc000000 == 0x14000000:
                    at += isa.signed(w, 26)
                    continue
                if w & 0xfc000000 == 0x94000000 or w & 0xfffffc1f == 0xd63f0000:
                    if register < 19:
                        break
                    at += 1
                    continue
                if w & 0xfe000000 == 0xd6000000:
                    break
                if w & 0xff000010 == 0x54000000 or w & 0x7e000000 == 0x34000000:
                    pending.append((at + isa.signed(w >> 5, 19), register))
                elif w & 0x7e000000 == 0x36000000:
                    pending.append((at + isa.signed(w >> 5, 14), register))
                else:
                    insn = next(MD.disasm(struct.pack('<I', w), 0), None)
                    if insn is None or f'x{register}' in _writes(insn) or f'w{register}' in _writes(insn):
                        break
                at += 1
    for at, target in sites.items():
        address, slot = text['vm'] + 4 * at, refs.get(target)
        if slot is None:
            raise ValueError(f'{address:#x}: 选择子 {target:#x} 没有 selref')
        struct.pack_into('<I', data, start + 4 * at, isa.ldr_literal(address, slot, words[at] & 31))
    return data, [hex(text['vm'] + 4 * at) for at in sorted(sites)]
