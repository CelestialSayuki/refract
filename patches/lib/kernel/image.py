"""Read classic split prelinked Mach-O images, including plist IDREFs."""
from functools import cached_property
from pathlib import Path
import base64
import copy
import struct
import subprocess
import platform
import shutil
import xml.etree.ElementTree as ET

import numpy as np


def nm_binary():
    """GNU nm cannot read arm64 Mach-O; prefer llvm-nm on Linux hosts."""
    candidates = ('nm', 'llvm-nm') if platform.system() == 'Darwin' else ('llvm-nm', 'nm')
    for candidate in candidates:
        if shutil.which(candidate):
            return candidate
    return candidates[-1]


def write_output(work, name, data):
    """补丁步骤写输出内核，返回路径字符串。"""
    output = Path(work) / name
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(data)
    return str(output)


class Kernel:
    def __init__(self, path, data=None):
        self.path = Path(path)
        self.data = self.path.read_bytes() if data is None else data
        self.segs = self.segments(0)
        pi = next(s for s in self.segs if s['name'] == '__PRELINK_INFO')
        self.xml = self.data[pi['fo']:pi['fo'] + pi['fs']].rstrip(b'\0')

    @cached_property
    def info(self):
        root = ET.fromstring(self.xml[self.xml.find(b'<dict>'):self.xml.rfind(b'</dict>') + 7])
        self.ids = {e.attrib['ID']: e for e in root.iter() if 'ID' in e.attrib}
        return self.decode(root)

    @cached_property
    def kexts(self):
        found = {}
        for e in self.info['_PrelinkInfoDictionary']:       # 同一个标识出现两次时留有代码的那个
            bid = e['CFBundleIdentifier']
            if bid not in found or '_PrelinkExecutableLoadAddr' in e or '_PrelinkKmodInfo' in e:
                found[bid] = e
        return found

    def decode(self, e):
        if 'IDREF' in e.attrib:
            return self.decode(self.ids[e.attrib['IDREF']])
        children = list(e)
        if e.tag == 'dict':
            return {children[i].text: self.decode(children[i + 1]) for i in range(0, len(children), 2)}
        if e.tag == 'array':
            return [self.decode(c) for c in children]
        if e.tag in ('key', 'string'):
            return e.text or ''
        if e.tag == 'integer':
            t = e.text or '0'
            return int(t, 16 if t.lower().startswith('0x') else 10)
        if e.tag in ('true', 'false'):
            return e.tag == 'true'
        if e.tag == 'data':
            return base64.b64decode(e.text or '')
        raise ValueError(f'unsupported plist element {e.tag}')

    def commands(self, header=0):
        if struct.unpack_from('<I', self.data, header)[0] != 0xfeedfacf:
            raise ValueError('not a 64-bit Mach-O')
        n, size = struct.unpack_from('<II', self.data, header + 16)
        p = header + 32
        commands = []
        for _ in range(n):
            cmd, length = struct.unpack_from('<II', self.data, p)
            if length < 8 or p + length > header + 32 + size:
                raise ValueError('invalid Mach-O command size')
            commands.append((cmd, self.data[p:p + length]))
            p += length
        if p != header + 32 + size:
            raise ValueError('load-command size mismatch')
        return commands

    def segments(self, header=0):
        out = []
        for cmd, raw in self.commands(header):
            if cmd != 25:
                continue
            vm, vs, fo, fs, maxp, initp, nsect, flags = struct.unpack_from('<QQQQiiII', raw, 24)
            sections = []
            for i in range(nsect):
                s = raw[72 + i * 80:152 + i * 80]
                sections.append(dict(name=s[:16].rstrip(b'\0').decode(),
                                     addr=struct.unpack_from('<Q', s, 32)[0],
                                     size=struct.unpack_from('<Q', s, 40)[0],
                                     offset=struct.unpack_from('<I', s, 48)[0], raw=s))
            out.append(dict(name=raw[8:24].rstrip(b'\0').decode(), vm=vm, vs=vs,
                            fo=fo, fs=fs, maxp=maxp, prot=initp, sections=sections, raw=raw))
        return out

    def offset(self, va, size=1):
        s = self.__dict__.get('_near')                                   # 接连的读取多半在同一段
        if s is not None and s['vm'] <= va and va + size <= s['vm'] + s['fs']:
            return s['fo'] + va - s['vm']
        for s in self.segs:
            if s['vm'] <= va and va + size <= s['vm'] + s['fs']:
                self._near = s
                return s['fo'] + va - s['vm']
        raise ValueError(f'address not file-backed: {va:#x}+{size:#x}')

    def offsets(self, vas, size=1):
        """offset 的数组版；不在文件里的给 -1。"""
        vas = np.asarray(vas, np.uint64)
        out = np.full(len(vas), -1, np.int64)
        for s in self.segs:
            if s['fs'] >= size:
                hit = (vas >= s['vm']) & (vas <= s['vm'] + s['fs'] - size) & (out < 0)
                out[hit] = (vas[hit] - np.uint64(s['vm'])).astype(np.int64) + s['fo']
        return out

    def read(self, va, size):
        off = self.offset(va, size)
        return self.data[off:off + size]

    def ksegments(self, bundle):
        return self.segments(self.offset(self.kexts[bundle]['_PrelinkExecutableLoadAddr']))

    def symbols(self):
        process = subprocess.run([nm_binary(), '-n', str(self.path)],
                                 capture_output=True, text=True, check=True)
        out = {}
        for line in process.stdout.splitlines():
            fields = line.split()
            if len(fields) >= 3:
                try:
                    out[fields[2]] = int(fields[0], 16)
                except ValueError:
                    pass
        return out

    def slot_array(self):
        """KASLR 表里的指针槽地址，按表里的次序。"""
        blob = self.info['_PrelinkLinkKASLROffsets']
        base = next(s['vm'] for s in self.segs if s['name'] == '__PRELINK_TEXT')
        cached = getattr(self, '_slide_cache', None)
        if cached is None or cached[0] is not blob or cached[1] != base:
            words = np.frombuffer(blob[:len(blob) // 4 * 4], '<u4')
            if words[0] != len(words) - 1:
                raise ValueError('KASLR count mismatch')
            cached = self._slide_cache = (blob, base, words[1:].astype(np.uint64) + np.uint64(base))
        return cached[2]

    def slide_slots(self):
        return self.slot_array().tolist()

    def claims(self):
        out = []
        for bundle, info in self.kexts.items():
            if '_PrelinkExecutableLoadAddr' not in info:
                continue
            if '_PrelinkInterfaceUUID' in info:
                # KPI interface headers are coalesced 0x80-byte records; their
                # original LINKEDIT commands/size fields no longer describe mapped storage.
                address = info['_PrelinkExecutableLoadAddr']
                out.append((address, address + 0x80, bundle + '/interface header'))
                continue
            for s in self.ksegments(bundle):
                if s['vs']:
                    out.append((s['vm'], s['vm'] + s['vs'], bundle + '/' + s['name']))
        return out


class Editor:
    """对一份内核逐处改写：每处先核对原内容。kernel 始终是改过的样子，后面的步骤可以接着用它。"""

    def __init__(self, kernel):
        self.kernel = copy.copy(kernel)
        self.kernel.data = bytearray(kernel.data)
        self.caves = []

    @property
    def data(self):
        return self.kernel.data

    def write(self, address, before, after):
        """before / after 是指令字或字节串；before 为 None 表示原内容应全是零。"""
        before, after = (struct.pack('<I', v & 0xffffffff) if isinstance(v, int) else v for v in (before, after))
        at = self.kernel.offset(address, len(after))
        old = self.data[at:at + len(before or after)]
        if old != before if before is not None else any(old):
            raise ValueError(f'原指令不符：{address:#x} 处是 {bytes(old).hex()}')
        self.data[at:at + len(after)] = after

    def place(self, address, code):
        """把代码写进分配好的空闲区，并记进 caves（报告用）。"""
        self.write(address, None, bytes(code))
        self.caves.append(dict(address=hex(address), size=len(code)))

    def set_prelink_info(self, xml):
        """换掉 __PRELINK_INFO 里的 plist，段大小不变。"""
        segment = next(s for s in self.kernel.segs if s["name"] == "__PRELINK_INFO")
        if len(xml) > segment["fs"]:
            raise ValueError("驱动清单放不进 __PRELINK_INFO")
        self.data[segment["fo"]:segment["fo"] + segment["fs"]] = xml.ljust(segment["fs"], b"\0")


def qwords(kernel, addresses, data=None):
    """这些地址上的 8 字节值（地址不要求对齐）。data：按 kernel 的段布局，从这份内容里读。"""
    out, todo = np.zeros(len(addresses), np.uint64), np.ones(len(addresses), bool)
    raw = np.frombuffer(kernel.data if data is None else bytes(data), np.uint8)
    for s in kernel.segs:
        here = todo & (addresses >= np.uint64(s['vm'])) & (addresses + np.uint64(8) <= np.uint64(s['vm'] + s['fs']))
        at = (addresses[here] - np.uint64(s['vm'])).astype(np.int64) + s['fo']
        out[here] = raw[at[:, None] + np.arange(8)].copy().view('<u8').ravel()
        todo &= ~here
    if todo.any():
        raise ValueError(f'address not file-backed: {int(addresses[todo][0]):#x}+0x8')
    return out


def text_refs(kernel, target, segment="__TEXT_EXEC"):
    """segment 里 adrp xN + add xN, xN 指向 target 的位置（adrp 的地址）。"""
    import numpy as np
    seg = next(g for g in kernel.segs if g["name"] == segment)
    base, raw = seg["vm"], kernel.read(seg["vm"], seg["fs"])
    w = np.frombuffer(raw[:len(raw) // 4 * 4], dtype="<u4").astype(np.int64)
    rel = 4 * np.arange(len(w), dtype=np.int64)          # 内核地址超出 int64，按相对偏移算
    pages = (((target & ~0xfff) - (base & ~0xfff)) - (((base & 0xfff) + rel) & ~0xfff)) >> 12
    want = 0x90000000 | ((pages & 3) << 29) | (((pages >> 2) & 0x7ffff) << 5)
    rd = w & 31
    hit = ((w & ~31) == want)[:-1] & (w[1:] == (0x91000000 | ((target & 0xfff) << 10) | (rd << 5) | rd)[:-1])
    return [base + int(r) for r in rel[:-1][hit]]
