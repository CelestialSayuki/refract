"""macOS（APPLE_KEXT_VTABLE_PADDING=1）与 iOS（=0）的 vtable 对应。

iOS vtable = macOS vtable 去掉 _RESERVED* 槽（内核基类实测逐槽一致：OSObject 39→15、IOService 272→168…）。
arm64e 虚调用带判别值（方法首个声明的名字哈希，即 vtable 槽链式修正里的 diversity），
（macOS 槽偏移, 判别值）唯一确定方法，由此换算 iOS 槽偏移。
"""
import struct

from patches.system.macos12.impl.kc.kextport.prelinked import Prelinked


def mac_vtable(fs, address_point):
    """从地址点起逐槽读链式修正（vtable 项都是 auth 指针），到第一个非 auth 项为止。"""
    out, a = [], address_point
    fx = fs.fixups
    while a in fx and fx[a].auth:
        out.append(fx[a])
        a += 8
    return out


M64 = (1 << 64) - 1
_PTRAUTH_KEY = bytes.fromhex("b5d4c9eb79104a796fec8b1b428781d4")


def _rotl(x, b):
    return ((x << b) | (x >> (64 - b))) & M64


def ptrauth_disc(name):
    """clang ptrauth_string_discriminator：SipHash-2-4（固定 key）% 0xFFFF + 1。name 不带 Mach-O 前导下划线。"""
    m = name.encode()
    k0, k1 = struct.unpack("<QQ", _PTRAUTH_KEY)
    v = [k0 ^ 0x736f6d6570736575, k1 ^ 0x646f72616e646f6d, k0 ^ 0x6c7967656e657261, k1 ^ 0x7465646279746573]

    def rnd():
        v[0] = (v[0] + v[1]) & M64; v[1] = _rotl(v[1], 13) ^ v[0]; v[0] = _rotl(v[0], 32)
        v[2] = (v[2] + v[3]) & M64; v[3] = _rotl(v[3], 16) ^ v[2]
        v[0] = (v[0] + v[3]) & M64; v[3] = _rotl(v[3], 21) ^ v[0]
        v[2] = (v[2] + v[1]) & M64; v[1] = _rotl(v[1], 17) ^ v[2]; v[2] = _rotl(v[2], 32)
    full = len(m) // 8 * 8
    for i in range(0, full, 8):
        mi = struct.unpack_from("<Q", m, i)[0]
        v[3] ^= mi; rnd(); rnd(); v[0] ^= mi
    b = len(m) << 56
    for i, c in enumerate(m[full:]):
        b |= c << (8 * i)
    v[3] ^= b; rnd(); rnd(); v[0] ^= b
    v[2] ^= 0xff
    for _ in range(4):
        rnd()
    return (v[0] ^ v[1] ^ v[2] ^ v[3]) % 0xffff + 1


def _reserved_sets(fs):
    if not hasattr(fs, "_reserved"):
        names = [n for n in fs.syms if "_RESERVED" in n]
        fs._reserved = ({fs.syms[n][0] for n in names}, {ptrauth_disc(n[1:]) for n in names})
    return fs._reserved


DISPATCH = "__ZN15OSMetaClassBase8DispatchE5IORPC"


def reserved(fs, fix):
    """填充槽：目标是 _RESERVED 桩。例外：macOS kext 的 vtable 里 OSMetaClassBase 的预留槽 3 填的是
    OSMetaClassBase::Dispatch（判别值仍是 _RESERVEDOSMetaClassBase3 的），也算填充。
    （判别值只有 16 位，单靠它判断会和大量真方法撞）"""
    addrs, discs = _reserved_sets(fs)
    if fix.target in addrs:
        return True
    return fix.div in discs and fs.syms.get(DISPATCH, (None,))[0] == fix.target \
        and fix.div != ptrauth_disc(DISPATCH[1:])


def unpad(fs, vt):
    """[(mac 下标, Fix)]，去掉填充槽后的顺序即 iOS 下标。"""
    return [(i, f) for i, f in enumerate(vt) if not reserved(fs, f)]


def mac_vtables(fs):
    """KC 里全部 __ZTV 符号 → (地址点, 槽列表)。"""
    out = {}
    for name, (va, _) in fs.syms.items():
        if name.startswith("__ZTV"):
            vt = mac_vtable(fs, va + 16)
            if vt:
                out[name] = (va + 16, vt)
    return out


class DiscMap:
    """（macOS 槽字节偏移, 判别值）→ iOS 槽字节偏移；同一键映射不一致即报错。"""

    def __init__(self, fs, vtables=None):
        self.map, self.conflict = {}, set()
        for name, (_, vt) in (vtables or mac_vtables(fs)).items():
            for new, (old, f) in enumerate(unpad(fs, vt)):
                key = (old * 8, f.div)
                if self.map.setdefault(key, new * 8) != new * 8:
                    self.conflict.add(key)

    def override(self, table):
        """宿主 iOS kext 类的实际槽（hostvt）：值为 iOS 偏移 / None（iOS 没有）/ "unknown"。"""
        self.over = dict(table)

    def __call__(self, off, disc):
        key = (off, disc)
        v = getattr(self, "over", {}).get(key, False)
        if v is None:
            raise KeyError(key)                     # iOS 没有这个方法：调用处换 brk
        if v == "unknown":
            raise ValueError(f"虚调用 {off:#x}/{disc:#06x} 落在 iOS 布局未知的宿主类上")
        if v is not False:
            return v
        if key in self.conflict:
            raise ValueError(f"虚调用 {off:#x}/{disc:#06x} 在不同类里对应不同 iOS 槽")
        return self.map[key]


def ios_vtable(kernel, address_point):
    exec_ranges = [(s["vm"], s["vm"] + s["fs"]) for s in kernel.segs if "EXEC" in s["name"]]
    out, a = [], address_point
    while True:
        v = struct.unpack("<Q", kernel.read(a, 8))[0]
        if not any(lo <= v < hi for lo, hi in exec_ranges):
            return out
        out.append(v)
        a += 8


def meta_alloc_index(fs):
    """OSMetaClass::alloc 在 iOS（去填充）MetaClass vtable 里的下标：拿任一 kext MetaClass vtable 量。"""
    for name, (va, _) in fs.syms.items():
        if name.startswith("__ZTVN") and name.endswith("9MetaClassE"):
            vt = unpad(fs, mac_vtable(fs, va + 16))
            for i, (_, f) in enumerate(vt):
                if (fs.sym_at(f.target) or "").endswith("9MetaClass5allocEv"):
                    return i
    raise ValueError("找不到 MetaClass::alloc")


def ios_classes(kernel, bundle, meta_ctor, alloc_index):
    """iOS kext 的类：在 Prelinked.classes 基础上补类 vtable 地址点 vt 与构造链。
    MetaClass::alloc → 构造函数链（深度优先跟进 kext 内 bl），记录每个函数存进对象首字的 vtable：
    链 = [(函数, vtable)...]，祖先在前。抽象类（alloc 为空）的 vtable 与 C2(meta) 构造函数从子类的链里取。"""
    p = Prelinked(kernel, bundle)
    classes = p.classes(meta_ctor)
    data_const = [(s["vm"], s["vm"] + s["vs"]) for s in p.segs if s["name"] == "__DATA_CONST"]
    funcs = p.functions()
    lo, hi = p.text[0], p.text[0] + p.text[1]
    import bisect

    def fend(f):
        j = bisect.bisect_right(funcs, f)
        return funcs[j] if j < len(funcs) else hi

    def chain(f, depth=0):
        """[(函数, vtable)]：按执行顺序，先进入被调构造函数。"""
        out = []
        if depth > 4:
            return out

        def on_bl(pc, t, regs):
            if lo <= t < hi and t != f:
                out.extend(chain(t, depth + 1))

        def on_str(pc, v, b):
            if v and b is None and any(a <= v < z for a, z in data_const):
                out.append((f, v))
        p.track(f, fend(f), on_bl, on_str)
        return out
    by_meta = {c["meta"]: n for n, c in classes.items()}
    for name, c in classes.items():
        alloc = struct.unpack("<Q", kernel.read(c["meta_vt"] + 16 + 8 * alloc_index, 8))[0]
        c["alloc"] = alloc
        c["chain"] = chain(alloc) if lo <= alloc < hi else []
        c["vt"] = c["chain"][-1][1] if c["chain"] else None
        c["ctor"] = None
    for name, c in classes.items():           # 父类的 vtable / C2(meta)：链里倒数第二项
        sup = by_meta.get(c["super_meta"])
        depth, cur = 2, sup
        while cur and len(c["chain"]) >= depth:
            f, vt = c["chain"][-depth]
            pc = classes[cur]
            if pc["vt"] is None or pc["vt"] == vt:
                pc["vt"] = vt
                pc["ctor"] = pc["ctor"] or f
            cur = by_meta.get(pc["super_meta"])
            depth += 1
    return p, classes
