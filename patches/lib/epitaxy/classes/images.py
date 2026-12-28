"""旧、新两个内核的统一视图。名字里的 12/13 是最早那次移植（12.5.8 → 13.7）留下的，意思是旧/新。

K12：合并式 KC（patches.lib.kernel.merged_kc），kext 代码 = 桩头后的一段 __TEXT_EXEC，无符号。
Split：同一套接口，旧内核是分段预链接 KC 时用（PORT.SPLIT_OLD），`bl 桩` 先换成 `bl 真目标`，看起来就和合并式一样。
K13：分段预链接 KC，kext 是独立 Mach-O，内核导出符号（地址→名字）来自 LC_SYMTAB。
两边都提供 code(bundle) → [(基址, bytes)]，供 calls 模块统一处理。
"""
import copy
import functools
import struct
from pathlib import Path

import numpy as np

from patches.lib.epitaxy.classes import port
from patches.lib.kernel.image import Kernel
from patches.lib.kernel.merged_kc import MergedKC, Stub, va_of

PORT = port.current()


@functools.lru_cache(maxsize=None)
def _kernel(path):
    """同一个内核文件一次运行只解析一遍；Kernel 当只读用。"""
    return Kernel(path)


def _memo(kernel):
    return kernel.__dict__.setdefault("_epitaxy_memo", {})


def per_kernel(copied=copy.copy):
    """装饰 f(image, *参数)：结果按内核内容只算一次。每次给一份副本（copied），调用方改了不影响别人；结果不会被改的传 None。"""
    def wrap(f):
        @functools.wraps(f)
        def cached(image, *args):
            memo, key = _memo(image.kernel), (f.__module__, f.__name__, args)
            if key not in memo:
                memo[key] = f(image, *args)
            return copied(memo[key]) if copied else memo[key]
        cached.remember = lambda image, value, *args: _memo(image.kernel).__setitem__((f.__module__, f.__name__, args), value)      # 别的进程算好的
        return cached
    return wrap


class _Kexts(dict):
    """kernel.kexts 的视图：虚拟 kext 只能按名字取，不参与遍历。"""

    def __init__(self, real, virtual):
        super().__init__(real)
        self._virtual = virtual

    def __getitem__(self, key):
        if key in self._virtual:
            return self._virtual[key]
        return super().__getitem__(key)

    def get(self, key, default=None):
        return self._virtual[key] if key in self._virtual else super().get(key, default)

    def __contains__(self, key):
        return key in self._virtual or super().__contains__(key)


@per_kernel(None)
def _merged(image):
    return MergedKC(image.kernel)


class Merged:
    merged = True

    def __init__(self, path=PORT.K12_PATH):
        self.kernel = _kernel(Path(path))
        self.kc = _merged(self)
        virtual = {}
        for name, v in PORT.VIRTUAL.items():
            info = {k: x for k, x in self.kernel.kexts[v["parent"]].items()
                    if k in ("CFBundleName", "CFBundleVersion", "CFBundlePackageType", "ModuleIndex", "OSBundleCompatibleVersion")}
            info.update(CFBundleIdentifier=name, CFBundleExecutable=name.rsplit(".", 1)[-1], IOKitPersonalities={}, Virtual=dict(v))
            virtual[name] = info
        self._kexts = _Kexts(self.kernel.kexts, virtual)

    @property
    def kexts(self):
        return self._kexts

    def stub(self, bundle):
        v = PORT.VIRTUAL.get(bundle)
        if v:
            parent = self.kc.stub_of(v["parent"])
            return Stub(parent.index, parent.offset, v["lo"], v["hi"] - v["lo"], v["hi"] - v["lo"])
        return self.kc.stub_of(bundle)

    @per_kernel()
    def code(self, bundle):
        stub = self.stub(bundle)
        return [(stub.code, self.kc.code(stub))] if stub and stub.size else []

    @per_kernel(None)
    def kernel_text(self):
        seg = next(s for s in self.kernel.segs if s["name"] == "__TEXT_EXEC")
        return seg["vm"], self.kernel.read(seg["vm"], seg["fs"])

    def texts(self):
        """全部代码：[(基址, bytes)]。"""
        return [self.kernel_text()]

    def ranges(self, *names):
        """这些段的地址范围。"""
        return [(s["vm"], s["vm"] + s["vs"]) for s in self.kernel.segs if s["name"] in names]


class K13:
    merged = False

    def __init__(self, path=None):
        self.kernel = _kernel(Path(path or PORT.K13_PATH))

    @property
    def kexts(self):
        return {b: i for b, i in self.kernel.kexts.items() if b not in PORT.REPLACED} if PORT.REPLACED else self.kernel.kexts

    @per_kernel()
    def code(self, bundle):
        info = self.kernel.kexts[bundle]
        if "_PrelinkExecutableLoadAddr" not in info or "_PrelinkInterfaceUUID" in info:
            return []                                    # KPI 接口头（0x80 字节合并记录）没有代码
        return [(s["vm"], self.kernel.read(s["vm"], s["fs"]))
                for s in self.kernel.ksegments(bundle) if s["name"] == "__TEXT_EXEC" and s["fs"]]

    @per_kernel(None)
    def kernel_text(self):
        seg = next(s for s in self.kernel.segs if s["name"] == "__TEXT_EXEC")
        return seg["vm"], self.kernel.read(seg["vm"], seg["fs"])

    def ranges(self, *names):
        """这些段的地址范围。"""
        return [(s["vm"], s["vm"] + s["vs"]) for s in self.kernel.segs if s["name"] in names]

    def stub_target(self, va, chunks):
        """13 的 kext 经桩函数调外部：adrp x16,页; ldr x16,[x16,偏移]; br x16。读 GOT 槽里的链式指针得到真正目标；不是桩返回 None。"""
        for base, raw in chunks:
            if base <= va and va + 12 <= base + len(raw):
                a, b, c = struct.unpack_from("<III", raw, va - base)
                break
        else:
            return None
        if (a & 0x9f00001f) != 0x90000010 or (b & 0xffc003ff) != 0xf9400210 or c != 0xd61f0200:
            return None
        imm = ((a >> 29) & 3) | (((a >> 5) & 0x7ffff) << 2)
        if imm & 0x100000:
            imm -= 0x200000
        slot = ((va & ~0xfff) + (imm << 12)) + (((b >> 10) & 0xfff) << 3)
        return va_of(struct.unpack("<Q", self.kernel.read(slot, 8))[0])

    @property
    def symbols(self):
        """名字 → 地址（nm 解析，约 5000 个内核导出）。"""
        return _symbols(self)

    def names(self):
        """地址 → 名字（同地址多名字取字典序第一个）。"""
        out = {}
        for name, address in sorted(self.symbols.items(), reverse=True):
            out[address] = name
        return out


@per_kernel(None)
def _symbols(image):
    return image.kernel.symbols()


class _SplitKC(MergedKC):
    """Split 的 MergedKC 接口：桩头换成 kext 自己的 __TEXT_EXEC，指针槽来自 KASLR 表。"""
    direct = True                                        # 代码取虚表：adrp; add 直接得槽 0

    def __init__(self, image):
        self.k = image.kernel
        self.stubs = []
        for bundle in image.kernel.kexts:
            for base, raw in K13.code(image, bundle)[:1]:
                self.stubs.append(Stub(len(self.stubs), image.kernel.offset(base), base, len(raw), len(raw)))
                self.stubs[-1].bundle = bundle
        self._by_name = {s.bundle: s for s in self.stubs}
        self._cstrings = [(x["addr"], x["size"]) for s in image.kernel.segs + _all_segments(image) if s["name"] == "__TEXT"
                          for x in s["sections"] if x["name"] == "__cstring"]

    def stub_of(self, bundle):
        return self._by_name.get(bundle)

    def cstring(self, address):
        hit = next(((lo, n) for lo, n in self._cstrings if lo <= address < lo + n), None)
        return self.k.read(address, hit[0] + hit[1] - address).split(b"\0")[0].decode("latin1") if hit else None

    def pointer_slots(self):
        if getattr(self, "_pointers", None) is None:
            self._pointers = set(self.k.slide_slots())
        return self._pointers


def _all_segments(image):
    return [s for bundle in image.kernel.kexts for s in _segments(image.kernel, bundle)]


def _unstub(source):
    """每条 `bl/b 桩` 换成直接跳真目标的内核副本。"""
    kernel = copy.copy(source.kernel)
    data = bytearray(kernel.data)
    for bundle in kernel.kexts:
        chunks = source.code(bundle)
        for base, raw in chunks:
            w = np.frombuffer(raw[:len(raw) // 4 * 4], "<u4").copy()
            at = np.nonzero((w & 0x7c000000) == 0x14000000)[0]
            if not len(at):
                continue
            step = (w[at] & 0x3ffffff).astype(np.int64)
            target = [base + 4 * t for t in (at + step - ((step >> 25) << 26)).tolist()]
            known = {t: source.stub_target(t, chunks) for t in set(target)}
            for i, t in zip(at.tolist(), target):
                real = known[t]
                if real is not None and abs(real - base - 4 * i) < 1 << 27:
                    w[i] = int(w[i]) & 0xfc000000 | (real - base - 4 * i) // 4 & 0x3ffffff
            offset = kernel.offset(base, len(raw))
            data[offset:offset + 4 * len(w)] = w.tobytes()
    kernel.data = bytes(data)
    kernel.__dict__["_epitaxy_memo"] = {}
    return kernel


@per_kernel(None)
def _split(image):
    kernel = _unstub(image)
    view = copy.copy(image)
    view.kernel = kernel
    return kernel, _SplitKC(view)


class Split(K13):
    """分段预链接的旧内核，接口同 Merged。"""

    def __init__(self, path=None):
        self.kernel = _kernel(Path(path or PORT.K12_PATH))
        self.kernel, self.kc = _split(self)

    @property
    def kexts(self):
        return self.kernel.kexts

    def stub(self, bundle):
        return self.kc.stub_of(bundle)

    def texts(self):
        return [self.kernel_text()] + [chunk for bundle in self.kexts for chunk in self.code(bundle)]

    def ranges(self, *names):
        return [(s["vm"], s["vm"] + s["vs"]) for s in self.kernel.segs + _all_segments(self) if s["name"] in names and s["vs"]]


K12 = Split if PORT.SPLIT_OLD else Merged


def view(kernel, same_as={}):
    """K12/K13 → epitaxy.match.Image（全部模块的代码、可找指针和字符串的数据段、桩解析）。same_as：模块改用这个名字。同一份只建一次。"""
    memo, key = _memo(kernel.kernel), ("view", type(kernel).__name__, tuple(sorted(same_as.items())))
    if key not in memo:
        memo[key] = _view(kernel, same_as)
    return memo[key]


def _view(kernel, same_as):
    import bisect
    from patches.lib.epitaxy.match import Image
    merged = kernel.merged
    modules = {}
    for bundle in kernel.kexts:
        code = kernel.code(bundle)
        if code:
            modules[same_as.get(bundle, bundle)] = code
    base, raw = kernel.kernel_text()
    if merged:                                              # 合并式：kext 代码接在内核本体后面，同一段
        raw = raw[:min(code[0][0] for code in modules.values()) - base]
    owned = [s for bundle in ([] if merged else kernel.kexts) for s in _segments(kernel.kernel, bundle)]
    data = [(s["vm"], kernel.kernel.read(s["vm"], s["fs"])) for s in kernel.kernel.segs + owned
            if s["fs"] and "EXEC" not in s["name"] and s["name"] not in ("__PRELINK_TEXT", "__PRELINK_INFO", "__LINKEDIT")]
    chunks = sorted(chunk for code in modules.values() for chunk in code)
    lows, memo = [c[0] for c in chunks], {}

    def resolve(va):
        if va not in memo:
            i = bisect.bisect_right(lows, va) - 1
            memo[va] = kernel.stub_target(va, [chunks[i]]) if i >= 0 else None
        return memo[va]
    modules["kernel"] = [(base, raw)]
    return Image(modules, data, *(() if merged else (resolve, kernel.names())))


def _segments(kernel, bundle):
    try:
        return kernel.ksegments(bundle)
    except (KeyError, ValueError):                          # KPI 接口记录没有自己的段
        return []
