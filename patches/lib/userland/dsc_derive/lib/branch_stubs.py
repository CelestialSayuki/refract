"""库内 __stubs：符号名 -> 桩地址。共享缓存把跨库 `bl stub` 优化成 `bl 分支岛`，抽成独立库后要指回这些桩。"""
import struct

from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM
from runtime_libraries import segments, commands, bindings

_md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
_md.detail = True


def library_stubs(data):
    """库内 符号名 -> __stubs 条目 vm。"""
    segs = segments(data)
    dyld = next(p for k, p, _ in commands(data) if k == 0x80000022)
    imports = {}
    for field in (16, 24, 32):
        start, size = struct.unpack_from('<II', data, dyld + field)
        if size:
            for r in bindings(data, start, size):
                imports[segs[r['segment']]['vm'] + r['offset']] = bytes(r['symbol'])

    def foff(vm):
        s = next(x for x in segs if x['vm'] <= vm < x['vm'] + x['filesize'])
        return s['file'] + vm - s['vm']

    sym2stub = {}
    for seg in segs:
        for sec in seg['sections']:
            if sec['name'] != '__stubs':
                continue
            for addr in range(sec['vm'], sec['vm'] + sec['size'], 12):
                ins = list(_md.disasm(data[foff(addr):foff(addr) + 12], addr))
                if len(ins) >= 2 and ins[0].mnemonic == 'adrp' and ins[1].mnemonic == 'ldr':
                    got = ins[0].operands[1].imm + ins[1].operands[1].mem.disp
                    if got in imports:
                        sym2stub[imports[got]] = addr
    return segs, sym2stub
