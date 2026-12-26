"""合成 13 风格 kext 时共用的零件：Mach-O 头模板、虚表槽位映射、对齐。整套流程在 family_build.py。
"""
import struct

from patches.lib.epitaxy.classes import data

TEMPLATE = "com.apple.driver.AppleT7000PMGR"          # 13 里真实 kext，借它的头结构
KPI_LIBS = {k: "8.0" for k in ("com.apple.kpi.mach", "com.apple.kpi.libkern", "com.apple.kpi.bsd",
                               "com.apple.kpi.iokit", "com.apple.kpi.unsupported", "com.apple.kpi.private")}
KMOD_INFO_SIZE = 0xc8
META_OBJ_SIZE = 0x28


def align(value, to=16):
    return (value + to - 1) & ~(to - 1)


def slot_pairs(base12, base13, pairs, fp12, fp13):
    """基类虚表 12→13 的槽下标映射：槽函数先看对应表，再看指纹；缺的按相邻已配槽的位移补，位移不一致就报错。"""
    from patches.lib.epitaxy.native import SequenceMatcher
    paired = set(pairs.values())
    t12 = [("P", pairs[x]) if x in pairs else ("F", fp12(x) or ("?", i)) for i, x in enumerate(base12)]
    t13 = [("P", x) if x in paired else ("F", fp13(x) or ("?", ~i)) for i, x in enumerate(base13)]
    out = {}
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, t12, t13, autojunk=False).get_opcodes():
        if tag == "equal":
            for k in range(i2 - i1):
                out[i1 + k] = j1 + k
    known = sorted(out)
    for i in range(len(base12)):
        if i in out:
            continue
        lo = max((p for p in known if p < i), default=None)
        hi = min((p for p in known if p > i), default=None)
        if lo is not None and hi is not None and out[lo] - lo == out[hi] - hi:
            out[i] = i + out[lo] - lo
        elif lo is not None and hi is None:
            out[i] = i + out[lo] - lo
        elif lo is None and hi is not None:
            out[i] = i + out[hi] - hi
    return {i: j for i, j in out.items() if 0 <= j < len(base13)}      # 外推到 13 表外 = 13 删了这个槽，不留越界下标


def ioservice_map(n12=167):
    """IOService 虚表 12→13 的槽映射：槽 0–11 不变，13 在槽 12 插入 IOService::Dispatch(IORPC)，12 起整体 +1
    （指纹对齐 96 个槽里 86 个 +1、9 个 0；唯一的离群 49→47 是误配。同一规律见虚调用偏移改写）。"""
    return {i: i if i < 12 else i + 1 for i in range(n12)}


def full_map(own_n, base12_n, mapping, base13_n):
    """子类虚表的 12 槽下标 → 13 下标：前 base12_n 槽走基类映射，其后是新增槽，接在 13 基类虚表之后。"""
    out = {i: mapping[i] for i in range(min(own_n, base12_n)) if i in mapping}
    for i in range(base12_n, own_n):
        out[i] = base13_n + (i - base12_n)
    return out


def place_slot(mapping, i, n13):
    """基类映射里没有的 12 槽 i 在 13 里的位置，只看两侧最近的已定槽：
    两侧之间没有空位 → 13 把它删了，返回 None；空位数正好等于缺的槽数 → 按顺序对上；其余情况定不了，报错（人工核实后写进 rewrite_classes.KEPT_VSLOTS）。"""
    lo = max((k for k in mapping if k < i), default=-1)
    hi = min((k for k in mapping if k > i), default=None)
    if hi is None:
        raise ValueError(f"覆盖槽 {i} 在基类最后一个已定槽 {lo} 之后，定不出位置")
    start = mapping[lo] if lo >= 0 else -1
    room, missing = mapping[hi] - start - 1, hi - lo - 1
    if room == 0:
        return None
    if room != missing or not start + i - lo < n13:
        raise ValueError(f"覆盖槽 {i} 夹在 {lo}→{start} 和 {hi}→{mapping[hi]} 之间，缺 {missing} 个槽、新内核有 {room} 个空位，定不出位置")
    return start + i - lo


def rebuild_vtable(own12, base12, base13, mapping, relocate, guesses=None, gone=()):
    """返回 (13 槽列表, 登记项)。覆盖槽落到映射后的下标；新增虚函数接在 13 基类虚表之后。
    guesses 给定时：映射里没有下标的覆盖槽交给 place_slot，结果记进 guesses（None = 13 已删这个虚函数，覆盖它的函数不放）；不给则报错。"""
    slots = list(base13)
    notes = []
    for i, target in enumerate(own12):
        if i < len(base12):
            if target == base12[i]:
                continue
            j = mapping.get(i)
            if j is None and i in gone:
                continue
            if j is None:
                if guesses is None:
                    raise ValueError(f"覆盖槽 {i} 在基类旧→新映射里没有下标")
                j = place_slot(mapping, i, len(slots))
                guesses.append((i, j))
                if j is None:
                    continue
            slots[j] = relocate(target)
            notes.append((i, j))
        else:
            slots.append(relocate(target))
            notes.append((i, len(slots) - 1))
    return slots, notes


def make_header(template_k13, bundle13, pieces, uuid):
    """以模板 kext 的头为底，改段命令的地址/大小/文件偏移与节，LINKEDIT/符号表清零，换 UUID。"""
    k = template_k13.kernel
    header = k.offset(k.kexts[bundle13]["_PrelinkExecutableLoadAddr"])
    n, size = struct.unpack_from("<II", k.data, header + 16)
    out = bytearray(k.data[header:header + 32 + size])
    p = 32
    for _ in range(n):
        cmd, length = struct.unpack_from("<II", out, p)
        if cmd == 0x19:
            name = bytes(out[p + 8:p + 24]).rstrip(b"\0").decode()
            if name == "__LINKEDIT":
                struct.pack_into("<QQQQ", out, p + 24, 0, 0, 0, 0)
            else:
                piece = pieces[name]
                struct.pack_into("<QQQQ", out, p + 24, piece["va"], piece["size"], piece["fo"], piece["size"])
                for i in range(struct.unpack_from("<I", out, p + 64)[0]):
                    q = p + 72 + 80 * i
                    sect = bytes(out[q:q + 16]).rstrip(b"\0").decode()
                    s = piece["sections"].get(sect, (piece["va"], 0))
                    struct.pack_into("<Q", out, q + 32, s[0])
                    struct.pack_into("<Q", out, q + 40, s[1])
                    struct.pack_into("<I", out, q + 48, piece["fo"] + (s[0] - piece["va"]) if s[1] else 0)
        elif cmd in (0x2, 0xb, 0x1e):                      # 符号表、动态符号表、split info：没有 LINKEDIT
            out[p + 8:p + length] = bytes(length - 8)
        elif cmd == 0x1b:
            out[p + 8:p + 24] = uuid
        p += length
    return bytes(out)
