"""12.5.8 合并式内核里 kext 数据对象的发现。

kext 的数据没有边界，散在内核共用的 __TEXT（字符串池）、__DATA_CONST（虚表、元类）、__DATA（全局变量）里，
只能从代码里 adrp+add/ldr 的引用反推。这里先做最确定的一类：虚表。

虚表在 __DATA_CONST，布局是 [0, 0（偏移与 RTTI 占位）, 槽 0, 槽 1, …]，对象里存的是槽 0 的地址（起点 + 0x10）；
代码里的构造函数写作 adrp x8,页; add x8,x8,低12位; add x8,x8,#0x10; str x8,[x0]。
槽值是链式重定位编码（低 36 位 + 0xfffffff000000000）。下一个虚表以 0,0 开头，据此切出长度。
"""
import struct

import numpy as np

from patches.lib.kernel.merged_kc import va_of


def is_pointer(value):
    """槽里的链式指针：高位带链信息，低 36 位落在内核映射 0xfffffff000000000 起的范围。"""
    return value != 0 and 0x004000000 <= (value & 0xfffffffff) < 0x0ff000000 and (value >> 36) != 0       # 上界排除多重继承的 offset-to-top（0xffff…ffc0）


def vtable_extent(kernel, start, limit=1024):
    """start 是虚表起点（两个 0 的位置）。返回槽数；起点不是 0,0 开头返回 None。"""
    try:
        head = struct.unpack("<QQ", kernel.read(start, 16))
    except ValueError:                                      # 不在文件里（__DATA 的零填充区）
        return None
    if head != (0, 0):
        return None
    return run(kernel, start + 16, limit, _pointers)


def _pointers(cells):
    """is_pointer 的数组版。"""
    low = cells & np.uint64(0xfffffffff)
    return (low >= 0x004000000) & (low < 0x0ff000000) & (cells >> np.uint64(36) != 0)


def run(kernel, at, limit, test):
    """at 起连续几个 8 字节过得了 test（数组 → 布尔数组），不看所在段的最后一个。每个段只整个判一遍，记在内核上。"""
    try:
        first = kernel.offset(at, 16)
    except ValueError:
        return 0
    seg = kernel._near                                      # offset 刚找到的那个段
    memo, key = kernel.__dict__.setdefault("_runs", {}), (test, seg["fo"], (at - seg["vm"]) % 8)
    if key not in memo:
        lo = seg["fo"] + key[2]
        cells = np.frombuffer(kernel.data, "<u8", (seg["fo"] + seg["fs"] - lo) // 8, lo)
        bad = ~test(cells)
        bad[-1] = True
        memo[key] = lo, np.nonzero(bad)[0]
    lo, bad = memo[key]
    i = (first - lo) // 8
    return min(limit, int(bad[np.searchsorted(bad, i)]) - i)


def extents(kernel, starts, limit, test):
    """starts 处各虚表的槽数；不是 0,0 开头、不在文件里的给 -1。"""
    head, out = kernel.offsets(starts, 16), np.full(len(starts), -1)
    cells = np.frombuffer(kernel.data, np.uint8)
    at = np.nonzero(head >= 0)[0]
    at = at[~cells[head[at][:, None] + np.arange(16)].any(axis=1)]
    known = {}
    for i, start in zip(at.tolist(), starts[at].tolist()):
        if start not in known:
            known[start] = run(kernel, start + 16, limit, test)
        out[i] = known[start]
    return out


def address_pairs(w, base):
    """指令数组里 adrp xN; add …,xN,#… 相邻的地方：(下标, 取到的地址)。"""
    i = np.nonzero(((w[:-1] & 0x9f000000) == 0x90000000) & ((w[1:] & 0xff800000) == 0x91000000) & ((w[1:] >> 5) & 31 == w[:-1] & 31))[0]
    first, second = w[i].astype(np.int64), w[i + 1].astype(np.int64)
    page = first >> 29 & 3 | (first >> 5 & 0x7ffff) << 2
    page -= (page >> 20) << 21
    here = (np.uint64(base) + (4 * i).astype(np.uint64)) & ~np.uint64(0xfff)
    return i, here + (page << 12).astype(np.uint64) + (second >> 10 & 0xfff).astype(np.uint64)


def secondaries(kernel, start, slots):
    """多重继承的次级虚表：主虚表槽之后紧跟 [offset-to-top(负数), 0(RTTI), 槽…]，可以连着好几张。
    返回 [(offset_to_top 原值, [槽目标 VA…])]；没有次级虚表返回 []。"""
    out = []
    at = start + 16 + 8 * slots
    while True:
        try:
            top, rtti = struct.unpack("<QQ", kernel.read(at, 16))
        except ValueError:
            break
        if top < 0xfffffffffffff000 or rtti != 0:
            break
        at += 16
        targets = []
        while True:
            try:
                (v,) = struct.unpack("<Q", kernel.read(at, 8))
            except ValueError:
                break
            if not is_pointer(v) or v >= 0xfffffffffffff000:
                break
            targets.append(va_of(v))
            at += 8
        out.append((top, targets))
    return out


def vtables(kc, stub, kernel):
    """kext 代码里 'adrp; add; add #0x10' 取到的虚表起点 → 槽数。"""
    memo = kc.__dict__.setdefault("_vtables", {})
    if (stub.code, stub.size) in memo:
        return dict(memo[stub.code, stub.size])
    raw = kc.code(stub)
    w = np.frombuffer(raw[:len(raw) // 4 * 4], dtype="<u4")
    direct = getattr(kc, "direct", False)
    i, starts = address_pairs(w, stub.code)
    if direct:
        starts -= np.uint64(16)
    else:                                                   # 第三条还得是 add …,#0x10
        i, starts = i[i < len(w) - 2], starts[i < len(w) - 2]
        starts = starts[(w[i + 2] & 0xffbfffe0) == (0x91004000 | (w[i + 1] & 31) << 5)]
    slots = extents(kernel, starts, 1024, _pointers)
    out = {start: n for start, n in zip(starts.tolist(), slots.tolist()) if n > 0 or n == 0 and not direct}
    memo[stub.code, stub.size] = out
    return dict(out)


def slot_targets(kernel, start, slots):
    """虚表各槽解出的地址（从 start 的第 0 个真实槽起）。"""
    raw = kernel.read(start + 16, slots * 8)
    return [va_of(v) for v in struct.unpack(f"<{slots}Q", raw)]


def body(kernel, f):
    """函数体，跳转和取地址换成绝对目标，两处代码才好比。只看到第一个无条件离开为止。"""
    from patches.lib.epitaxy.classes.rewrite_isa import decode
    out = []
    for a in range(f, f + 0x400, 4):
        w = struct.unpack("<I", kernel.read(a, 4))[0]
        d = decode(w, a)
        out.append(d if d[0] in ("b", "bl", "bcond", "cbz", "tbz", "adrp", "adr") else w)
        if d[0] in ("ret", "b", "br", "stop"):
            break
    return out
