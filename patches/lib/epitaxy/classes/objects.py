"""一个 kext 代码引用的数据对象 → family_build 的 spec 片段（strings / blobs / data / got / 需要外部对应的地址）。

12 的合并内核里 kext 的数据没有边界信息，这里按引用反推：
- 谁引用：内核本体代码（__TEXT_EXEC 里 kext 桩之前的部分）、各 kext 的代码。被内核本体引用的对象归内核，需要 12→13 对应（datamap / data_symbols）。
- 只被本家族引用的归本家族，要搬；范围从被引用地址起，到"任何代码引用的下一个地址"或"ModuleIndex 更大的 kext 的最小独占引用"为止（取小者）。
- __DATA_CONST 里只经 `adrp+ldr` 取 8 字节指针值、且是链式指针槽的，是内核指针表（GOT）槽：成员自己放一个槽，值经 remap。
- 字符串（__TEXT.__cstring 里引用的、以 NUL 结尾的可打印串）按串搬；__TEXT.__const 里的非串对象按块搬（含指针的由 family_build 放进 __DATA_CONST）。
"""
import struct
from collections import defaultdict

from patches.lib.epitaxy.classes import port
from patches.lib.epitaxy.classes.images import K12
from patches.lib.kernel.merged_kc import Stub, va_of

PORT = port.current()

REFS = _ORDERED = None
DATA_CAP = 0x10000


def _refs():
    """{地址: 引用者集合}，引用者 = bundle 或 'kernel'（内核本体代码）。"""
    global REFS
    if REFS is None:
        k = K12()
        who = defaultdict(set)
        first = min(s.code for s in (k.stub(b) for b in k.kexts) if s and s.size)
        base, raw = k.kernel_text()
        kernel_only = Stub(-1, 0, base, first - base, first - base)
        for a in k.kc.references(kernel_only):
            who[a].add("kernel")
        for b in k.kexts:
            s = k.stub(b)
            if s and s.size:
                for a in k.kc.references(s):
                    who[a].add(b)
        REFS = who
    return REFS


def _sections(k12):
    return [(x["addr"], x["addr"] + x["size"], s["name"] + "." + x["name"])
            for s in k12.kernel.segs for x in s["sections"] if x["size"]]


def section_of(sections, address):
    for lo, hi, name in sections:
        if lo <= address < hi:
            return name
    return None


def _is_cstring(k12, address):
    for size in (1024, 256, 64, 16):
        try:
            raw = k12.kernel.read(address, size)
            break
        except ValueError:
            continue
    else:
        return False
    end = raw.find(b"\0")
    return end >= 0 and all(32 <= c < 127 or c in (9, 10, 27) for c in raw[:end])               # 27 = ESC（日志里的 ANSI 颜色码）


def analyze(bundles, k12=None):
    """bundles：同一个家族的全部成员（它们之间的引用算"自己人"）。返回 dict：
      per[bundle] = dict(strings{addr: bytes}, blobs[(lo,hi)], data[(lo,hi)], got{slot: value}, kernel_refs[addr], other_refs[addr])"""
    from patches.lib.epitaxy.classes import data
    k12 = k12 or K12()
    global _ORDERED
    who = _refs()
    sections = _sections(k12)
    family = set(bundles)
    pointers = k12.kc.pointer_slots()
    order = {b: k12.kexts[b]["ModuleIndex"] for b in k12.kexts if "ModuleIndex" in k12.kexts[b]}
    # 每个 kext 的"独占引用"（只有它自己引用）按 ModuleIndex 排序，给对象范围当上界
    if _ORDERED is None or _ORDERED[0] is not who:
        _ORDERED = who, sorted((order[b], a) for a, w in who.items() if len(w) == 1 for b in w if b in order), sorted(who)
    _, exclusive, every = _ORDERED
    import bisect

    def next_ref(address, index):
        i = bisect.bisect_right(every, address)
        end = every[i] if i < len(every) else address + 0x1000
        j = bisect.bisect_right(exclusive, (index, 1 << 64))                 # 第一个 ModuleIndex 大于本 kext 的独占引用
        while j < len(exclusive) and exclusive[j][1] <= address:
            j += 1
        if j < len(exclusive):
            end = min(end, exclusive[j][1])
        return end

    result = {}
    for bundle in bundles:
        stub = k12.stub(bundle)
        refs = k12.kc.references(stub)
        out = dict(strings={}, blobs=[], data=[], got={}, kernel_refs=[], other_refs=[], skipped=[])
        # 本 kext 构造函数里取到的类虚表：范围按槽数算全（只按"下一个被引用地址"截会把大虚表截成一小段；
        # 编译器去虚化后会用 adrp+add+ldr 以很大的偏移直接读本类虚表的槽，截短后读到的是后面别的对象）
        vt_end = {s: s + 16 + 8 * n + sum(16 + 8 * len(t) for _, t in data.secondaries(k12.kernel, s, n))       # 连同多重继承的次级虚表
                  for s, n in data.vtables(k12.kc, stub, k12.kernel).items()}
        for a in refs:
            sec = section_of(sections, a)
            owners = who[a]
            if sec is None or stub.code <= a < stub.end:
                continue
            outsiders = owners - family - {"kernel"}
            kernel = "kernel" in owners
            if sec == "__TEXT.__cstring":
                if _is_cstring(k12, a):
                    raw = k12.kernel.read(a, 1024) if True else b""
                    out["strings"][a] = raw[:raw.index(b"\0") + 1]
                else:
                    out["skipped"].append((a, "cstring 里不是串"))
                continue
            if sec in ("__TEXT.__text", "__TEXT_EXEC.__text"):
                continue
            if sec == "__DATA_CONST.__const" and a in pointers and a % 8 == 0 and len(outsiders) >= 0 and _only_ldr(k12, stub, a):
                value = k12.kernel.read(a, 8)
                out["got"][a] = va_of(struct.unpack("<Q", value)[0])
                continue
            if sec == "__TEXT.__const":                                  # 只读常量：按值复制（范围到下一个被引用地址）
                end = min(next_ref(a, k12.kexts[bundle]["ModuleIndex"]), next(hi for lo, hi, _ in sections if lo <= a < hi))
                end = a + PORT.EXTENT[a] if a in PORT.EXTENT else end
                if a in vt_end:
                    end = max(end, vt_end[a])
                out["blobs"].append((a, end))
                continue
            if kernel:
                out["kernel_refs"].append(a)
                continue
            if len(outsiders) >= 2 and not (a in vt_end and stub.code <= va_of(struct.unpack("<Q", k12.kernel.read(a + 16 + 7 * 8, 8))[0]) < stub.end):      # getMetaClass 是自己的：自己的类虚表，子类在别的 kext 里
                out["other_refs"].append(a)                                # 被多个无关 kext 用：多半是别处导出的对象
                continue
            end = next_ref(a, k12.kexts[bundle]["ModuleIndex"])
            if a in vt_end:
                end = max(end, vt_end[a])
            end = a + PORT.EXTENT[a] if a in PORT.EXTENT else _clip_kmod(k12, a, end)
            if end - a > DATA_CAP and a not in PORT.EXTENT:
                raise ValueError(f"{bundle}: 数据对象 {a:#x} 到下一个被引用地址有 {end - a:#x}，定不出真实长度，查清后写进 objects.EXTENT")
            kind = "data" if sec.startswith("__DATA.") else "blobs"
            out[kind].append((a, end))
        for kind in ("blobs", "data"):
            out[kind].sort()
        result[bundle] = out
    return result


_KMOD = None


def _clip_kmod(k12, a, end):
    """对象不能越过 kmod_info 的末尾：12 里每个 kext 的静态数据（sysctl oid 等）紧接着自己的 kmod_info，后面就是别人的数据。
    不截的话，范围会一直延伸到下一个被代码引用的地址，把内核自己的 oid 连同它的外部指针一起拷进来（指针没有对应，上机是零内存）。"""
    global _KMOD
    if _KMOD is None:
        from patches.lib.epitaxy.classes.autospec import _pointers
        _KMOD = sorted(_pointers(k12.kernel, "__kmod_info"))
    import bisect
    i = bisect.bisect_right(_KMOD, a - 1)                       # 第一个 >= a 的 kmod_info
    if i < len(_KMOD) and _KMOD[i] < end:
        return max(_KMOD[i] + 0xc8, a + 8)
    return end


_LDR_CACHE = {}


def _only_ldr(k12, stub, address):
    """该地址在 stub 代码里是否只经 adrp+ldr(64 位) 访问，没有被 add 取地址或别的访问。"""
    key = stub.code
    if key not in _LDR_CACHE:
        kinds = defaultdict(set)
        for target, kind, _, _ in k12.kc.adrp_uses(stub):
            kinds[target].add(kind)
        _LDR_CACHE[key] = kinds
    return _LDR_CACHE[key].get(address) == {"ldr"}
