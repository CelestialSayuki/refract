"""palera1n KPF（15/16 共用）：在原版内核上匹配，再把改动逐字节并到当前内核。

原版决定指令语义；当前内核（已有各移植 kext）只决定 KPF 的代码洞放哪，两边都改过的字节必须一致。
"""
import fcntl
import json
import platform
import struct
import subprocess
import sys
from pathlib import Path

import numpy as np

from core.context import REPO
from core.host import architecture_issue
from core.jailbreak_mode import selected_mode
from patches.lib.kernel import kc_expand
from patches.lib.kernel.kext_layout import _gaps, written_spans
from patches.lib.kernel.image import Kernel, write_output
from patches.lib.kernel.step import KernelStep
from patches.lib.epitaxy import isa

TOOL = Path(REPO) / 'tools/palera1n-kpf'
CODE_SEGMENTS = ('__PLK_TEXT_EXEC', '__PRELINK_TEXT')


def _differences(a, b):
    if len(a) != len(b):
        raise ValueError('内核长度不同')
    return np.flatnonzero(np.frombuffer(a, np.uint8) != np.frombuffer(b, np.uint8))


def free_caves(stock, current):
    """原版和当前内核都没人用的可执行零区 [(地址, 大小)]。"""
    claims = []
    for kernel in (stock, current):
        claims += kernel.claims() + [(a, a + 8, 'KASLR') for a in kernel.slide_slots()]
        claims += [(s['addr'], s['addr'] + s['size'], s['name']) for seg in kernel.segs
                   if seg['name'] not in CODE_SEGMENTS for s in seg['sections'] if s['size']]
    caves = []
    for seg in stock.segs:
        if seg['name'] not in CODE_SEGMENTS or not seg['prot'] & 4:
            continue
        low, high = seg['vm'], seg['vm'] + seg['fs']
        used = [(a, b, 'cave') for a, b in written_spans(stock, current, low, high, claims)]
        for start, end in _gaps(low, high, claims + used):
            start = start + 15 & ~15
            if start >= end:
                continue
            zero = np.frombuffer(stock.read(start, end - start), np.uint8) == 0
            edges = np.flatnonzero(np.diff(np.concatenate(([False], zero, [False])).astype(np.int8)))
            for a, b in zip(edges[::2].tolist(), edges[1::2].tolist()):
                address = start + a + 15 & ~15
                if start + b - address >= 16:
                    caves.append((address, start + b - address))
    if not caves:
        raise ValueError('没有给 KPF 用的可执行空闲区')
    return caves


def _run(stock_path, caves, work, mode):
    binary = TOOL / 'palera1n-kpf.macos'
    with (TOOL / 'Makefile').open() as turn:
        fcntl.flock(turn, fcntl.LOCK_EX)                                # 几个构建同时编译会互相踩：一次一个
        force = ['-B'] if binary.exists() and architecture_issue(binary) else []
        subprocess.run(['make', '-s', *force, '-C', str(TOOL), binary.name, 'HOST_ARCH=' + platform.machine(),
                        'PYTHON=' + sys.executable], check=True)
    cave_file, events_file, output = work / 'caves.bin', work / 'kpf-events.jsonl', work / 'kc.palera1n.stock.raw'
    cave_file.write_bytes(b''.join(struct.pack('<QQ', *cave) for cave in caves))
    with (work / 'kpf.log').open('w') as log:
        subprocess.run([str(binary), str(Path(stock_path).resolve()), str(output), str(events_file),
                        str(cave_file), mode], stdout=log, stderr=subprocess.STDOUT, check=True)
    return output.read_bytes(), [json.loads(line) for line in events_file.read_text().splitlines()]


def _merge(stock, current, patched):
    old, now, new = (np.frombuffer(d, np.uint8) for d in (stock, current, patched))
    changed = _differences(stock, patched)
    clash = changed[(now[changed] != old[changed]) & (now[changed] != new[changed])]
    if len(clash):
        raise ValueError(f'KPF 与已有补丁改了同一字节：文件偏移 {int(clash[0]):#x}')
    merged = now.copy()
    merged[changed] = new[changed]
    return bytearray(merged.tobytes())


def _relative_literals(kernel, merged, low, size):
    """KPF 洞里的 ldr xN, <绝对地址>; blr/br xN 改成 nop; bl/b。

    洞在只读的 __PLK_TEXT_EXEC 里，不能登记 KASLR 槽；改成相对跳转就不受 slide 影响。
    """
    first = min(s['vm'] for s in kernel.segs if s['vs'])
    last = max(s['vm'] + s['vs'] for s in kernel.segs if s['vs'])
    base = kernel.offset(low, size)
    literals = {}
    for at in range(-low % 8, size - 7, 8):
        value, = struct.unpack_from('<Q', merged, base + at)
        if first <= value < last:
            literals[low + at] = value
    for at in range(0, size, 4):
        word, = struct.unpack_from('<I', merged, base + at)
        if word >> 24 == 0x58:                                              # ldr xN, 字面量
            literal = low + at + 4 * isa.signed(word >> 5, 19)
            if literal in literals:
                call, = struct.unpack_from('<I', merged, base + at + 4)
                encode = {0xd63f0000 | (word & 31) << 5: isa.bl, 0xd61f0000 | (word & 31) << 5: isa.b}.get(call)
                if encode is None:
                    raise ValueError(f'KPF 绝对地址不是用来跳转的：{low + at:#x}')
                struct.pack_into('<II', merged, base + at, isa.NOP, encode(low + at + 4, literals[literal]))
        elif isa.adr_target(word, low + at) in literals and word >> 31 == 0:
            raise ValueError(f'KPF 绝对地址被 adr 引用：{low + at:#x}')
    for address in literals:
        struct.pack_into('<Q', merged, base + address - low, 0)


def build(stock_path, current_path, work, mode, *, ssv):
    """ssv：该系统的 APFS 有 SSV（15 有，KPF 不改快照名；tvOS 16.6 没有那处检查）。"""
    work = Path(work)
    work.mkdir(parents=True, exist_ok=True)
    stock, current = Kernel(stock_path), Kernel(current_path)
    if len(stock.data) != len(current.data):
        # 当前内核扩过容：原版也扩这么多，两边布局才对得上
        size = lambda k, name: next(s['vs'] for s in k.segs if s['name'] == name)
        grown = [size(current, name) - size(stock, name) for name in ('__PLK_TEXT_EXEC', '__PRELINK_TEXT', '__PRELINK_DATA', '__PRELINK_INFO')]
        stock_path = kc_expand.build(stock_path, str(work / 'stock_expanded'), skip_stub=True, sizes=grown, allow_base_move=True)['output_kernel']
        stock = Kernel(stock_path)
    layout = [[(s['name'], s['vm'], s['vs'], s['fo'], s['fs'], s['prot']) for s in k.segs] for k in (stock, current)]
    if layout[0] != layout[1]:
        raise ValueError('原版与当前内核的段布局不同')
    patched, events = _run(stock_path, free_caves(stock, current), work, mode)
    missing = [e['name'] for e in events if e['type'] == 'patch' and e['required'] and not e['found']]
    if missing:
        raise ValueError(f'KPF 必需补丁没匹配到：{missing}')
    policy, = (e for e in events if e['type'] == 'policy')
    cave, = (e for e in events if e['type'] == 'cave')
    if bool(policy['ssv_required']) is not ssv or policy['root_remount_rw_patch'] is not (mode == 'rootful'):
        raise ValueError(f'KPF 策略与目标不符：{policy}')
    low, size = int(str(cave['address']), 0), cave['size']
    merged = _merge(stock.data, current.data, patched)
    _relative_literals(current, merged, low, size)
    return dict(jailbreak_layout=mode, root_remount_rw_patch=policy['root_remount_rw_patch'],
                caves=[dict(address=hex(low), size=size)], output_kernel=write_output(work, 'kc.palera1n.raw', merged))


class Palera1n(KernelStep):
    id = "kc.palera1n"
    feature = "palera1n"
    versions = ("ios15", "ios16", "ios17")
    after = ("kc.boot_volumes", "kc.legacy_sep", "kc.rtbuddy_legacy", "kc.touchid", "kc.paleinfo_runtime")
    note = "palera1n KPF"

    def build(self, ctx, source, work):
        return build(ctx.wk("kc.stock.raw"), source, work, selected_mode(ctx.t) or "rootless",
                     ssv="ssv" in ctx.t["system_policy"])
