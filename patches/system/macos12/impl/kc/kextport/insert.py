"""把 Port 生成的 kext 放进 iOS 旧式 prelinked KC：先扩容（kc_expand，允许 2MB 基址下移），多个 kext 依次
排开——头接在 __PRELINK_TEXT 头链末尾、代码放 __PLK_TEXT_EXEC 新增区、__DATA_CONST/__DATA 放 __PRELINK_DATA
新增区；写 kmod_info、Mach-O 头、plist 条目与 KASLR 表，最后按内核的方式走一遍头链复核。

被替换的 iOS kext（同 bundle id）不删条目（plist 里 ID/IDREF 交叉引用），只改名并去掉
AppleSecurityExtension，使它既不占 id 也不被当安全扩展启动；它的代码与数据原地闲置。"""
import base64
import hashlib
import json
import plistlib
import re
import struct
from pathlib import Path

from patches.lib.kext_layout import compact_plist, prelink_text_chain, verify_header_chain
from patches.lib import kc_expand
from patches.lib.kernel import Kernel

PROT = {"__TEXT": 1, "__TEXT_EXEC": 5, "__DATA": 3, "__DATA_CONST": 1, "__LINKEDIT": 1}
ORDER = ("__TEXT", "__TEXT_EXEC", "__DATA", "__DATA_CONST")
ZEROFILL = 1
PAGE = 0x4000


def _cmd_count(sections):
    return len(ORDER) + 1 + 5, sum(72 + 80 * len(sections.get(s, ())) for s in ORDER) + 72 + 24 + 80 + 24 + 16 + 16


def header_size(sections):
    return 32 + _cmd_count(sections)[1]


def macho_header(hdr_va, out, uuid):
    """节/段的文件偏移按原生 kext 写法：相对本头。没有的段写空段（头链与 OSKext 按名字找段）。"""
    segs, sections = dict(out["segs"]), out["sections"]
    tvm, tsz = segs.get("__TEXT", (hdr_va, 0))
    segs["__TEXT"] = (hdr_va, max(tvm + tsz - hdr_va, 0x1000))
    cmds = b""
    for name in ORDER:
        vm, size = segs.get(name, (0, 0))
        secs = sections.get(name, ())
        raw = struct.pack("<II16sQQQQiiII", 0x19, 72 + 80 * len(secs), name.encode(), vm, size,
                          (vm - hdr_va) & ((1 << 64) - 1) if size else 0, size, PROT[name], PROT[name], len(secs), 0)
        for sname, addr, ssize, flags, align in secs:
            off = 0 if flags & 0xff == ZEROFILL else addr - hdr_va
            raw += struct.pack("<16s16sQQIIIIIIII", sname.encode(), name.encode(), addr, ssize, off, align,
                               0, 0, flags, 0, 0, 0)
        cmds += raw
    cmds += struct.pack("<II16sQQQQiiII", 0x19, 72, b"__LINKEDIT", 0, 0, 0, 0, 1, 1, 0, 0)
    cmds += struct.pack("<IIIIII", 2, 24, 0, 0, 0, 0)                       # LC_SYMTAB
    cmds += struct.pack("<II", 0xb, 80) + bytes(72)                         # LC_DYSYMTAB
    cmds += struct.pack("<II", 0x1b, 24) + uuid                             # LC_UUID
    cmds += struct.pack("<IIQ", 0x2a, 16, 0)                                # LC_SOURCE_VERSION
    cmds += struct.pack("<IIII", 0x1e, 16, 0, 0)                            # LC_SEGMENT_SPLIT_INFO（头链要求）
    ncmds = len(ORDER) + 1 + 5
    return struct.pack("<IIIIIIII", 0xfeedfacf, 0x0100000c, 0, 0xb, ncmds, len(cmds), 1, 0) + cmds, segs


def kmod_info(name, version, hdr_va, size, start):
    raw = bytearray(0xc4)
    struct.pack_into("<QII", raw, 0, 0, 1, 0xffffffff)
    raw[0x10:0x10 + len(name)] = name.encode()
    raw[0x50:0x50 + len(version)] = version.encode()
    struct.pack_into("<IQQQQQQ", raw, 0x90, 0xffffffff, 0, hdr_va, size, 0, start, start)
    return bytes(raw)


def _entry_spans(xml):
    """_PrelinkInfoDictionary 数组里各条目 <dict> 的 [起, 止)。"""
    start = xml.index(b"<array>", xml.index(b"_PrelinkInfoDictionary")) + 7
    spans, depth, cur = [], 0, None
    for m in re.finditer(rb"<(/?)(dict|array)(/?)>", xml[start:]):
        if m.group(3):
            continue
        if m.group(1):
            if m.group(2) == b"array" and depth == 0:
                break
            depth -= 1
            if depth == 0 and m.group(2) == b"dict":
                spans.append((cur, start + m.end()))
        else:
            if depth == 0 and m.group(2) == b"dict":
                cur = start + m.start()
            depth += 1
    return spans


def neuter(xml, bundle):
    """iOS 条目改名、去掉 AppleSecurityExtension（只动本条目顶层的普通字符串/布尔，不碰 ID 定义）。"""
    ident = f"<key>CFBundleIdentifier</key><string>{bundle}</string>".encode()
    for a, z in _entry_spans(xml):
        body = xml[a:z]
        i = body.find(ident)
        if i < 0 or body.count(ident) != 1:
            continue
        new = body.replace(ident, ident.replace(bundle.encode(), f"com.refract.replaced.{bundle}".encode()))
        new = new.replace(b"<key>AppleSecurityExtension</key><true/>", b"")
        return xml[:a] + new + xml[z:]
    raise ValueError(f"plist 里找不到 {bundle} 的条目")


def patch_plist(k, data, entries, slots, replaced):
    base = next(s["vm"] for s in k.segs if s["name"] == "__PRELINK_TEXT")
    old = k.slide_slots()
    if len(set(slots)) != len(slots) or set(old) & set(slots):
        raise ValueError("KASLR 槽重复")
    words = [len(old) + len(slots)] + [a - base for a in old + slots]
    xml = k.xml
    key = xml.index(b"_PrelinkLinkKASLROffsets")
    start = xml.index(b"<data>", key) + 6
    end = xml.index(b"</data>", start)
    xml = xml[:start] + base64.b64encode(struct.pack("<" + "I" * len(words), *words)) + xml[end:]
    for b in replaced:
        xml = neuter(xml, b)
    blob = b""
    for info in entries:
        d = plistlib.dumps(info, fmt=plistlib.FMT_XML, sort_keys=False)
        blob += compact_plist(d[d.index(b"<dict>"):d.rindex(b"</dict>") + 7])
    pos = _entry_spans(xml)[-1][1]                  # 追加到数组末尾，原有 kext 顺序不变
    xml = xml[:pos] + blob + xml[pos:]
    pi = next(s for s in k.segs if s["name"] == "__PRELINK_INFO")
    if len(xml) > pi["fs"]:
        raise ValueError(f"prelink plist {len(xml):#x} 超出段 {pi['fs']:#x}")
    data[pi["fo"]:pi["fo"] + pi["fs"]] = xml.ljust(pi["fs"], b"\0")


def _align(v, a):
    return (v + a - 1) & ~(a - 1)


def insert(kernel_path, work, items, sizes, replaced=()):
    """items：[(port, bundle, info)]，按依赖顺序（被依赖的先 emit，后面的经 exports 解析到它）；
    port 已 plan()；info：plist 条目模板（无 _Prelink* 键）；sizes=(E, P, D, I)；replaced：要停用的 iOS 同名 kext。"""
    work = Path(work)
    rep = kc_expand.build(kernel_path, work / "expand", skip_stub=True, sizes=sizes, allow_base_move=True)
    k = Kernel(rep["output_kernel"])
    E, P, D, I = sizes
    seg = {s["name"]: s for s in k.segs}
    _, tail = prelink_text_chain(k)
    pt_end = seg["__PRELINK_TEXT"]["vm"] + seg["__PRELINK_TEXT"]["vs"]
    code_lo = seg["__PLK_TEXT_EXEC"]["vm"]
    code_hi = code_lo + E
    pd_hi = seg["__PRELINK_DATA"]["vm"] + seg["__PRELINK_DATA"]["vs"]
    pd_lo = pd_hi - D
    regions = [(tail, pt_end), (code_lo, code_hi), (pd_lo, pd_hi)]
    data = bytearray(k.data)
    code_cur, data_cur = code_lo, pd_lo
    entries, slots, report, failed = [], [], [], {}
    for port, bundle, info in items:
        guess = {s: [None] * len(port.segs[s]["sections"]) for s in ("__TEXT", "__DATA", "__DATA_CONST")
                 if s in port.segs}
        guess["__TEXT_EXEC"] = [None]
        room = _align(header_size(guess), 64)
        dc = port.segs.get("__DATA_CONST", {"vs": 0})
        try:
            out = port.emit(tail, room, code_cur, data_cur, data_cur + _align(dc["vs"] + 0x2000, 0x1000))
        except ValueError as e:                     # 先收齐所有 kext 的问题再报
            failed[bundle] = [str(e)]
            port.emitted = True
            continue
        if port.errors:
            failed[bundle] = port.errors[:8]
            continue
        kmod_va = out["kmod"]
        total = sum(sz for _, sz in out["segs"].values())
        blobs = list(out["blobs"])
        if not out["own_kmod"]:
            blobs = [(va, b) for va, b in blobs if va != kmod_va]
            blobs.append((kmod_va, kmod_info(bundle, info.get("CFBundleVersion", "1.0"), tail, total, out["start"])))
        uuid = hashlib.sha256(b"".join(b for _, b in blobs)).digest()[:16]
        hdr, segs = macho_header(tail, out, uuid)
        if len(hdr) > room:
            raise ValueError(f"{bundle} 头 {len(hdr):#x} 超出预留 {room:#x}")
        blobs.append((tail, hdr))
        for va, b in blobs:
            if not any(lo <= va and va + len(b) <= hi for lo, hi in regions):
                raise ValueError(f"{bundle} 块 {va:#x}+{len(b):#x} 不在新增区里（扩容不够）")
            off = k.offset(va, len(b))
            if any(data[off:off + len(b)]):
                raise ValueError(f"{bundle} 块 {va:#x} 落点不是空白")
            data[off:off + len(b)] = b
        if out["own_kmod"]:                         # 自己的 kmod_info：补 address/size（start/stop 已是 KASLR 槽）
            off = k.offset(kmod_va, 0xc4)
            struct.pack_into("<IQQQ", data, off + 0x90, 0xffffffff, 0, tail, total)
        text_size = segs["__TEXT"][1]
        entry = dict(info)
        entry.update({"CFBundleExecutable": bundle.rsplit(".", 1)[-1],
                      "_PrelinkExecutableRelativePath": bundle.rsplit(".", 1)[-1],
                      "_PrelinkExecutableLoadAddr": tail, "_PrelinkExecutableSourceAddr": tail,
                      "_PrelinkExecutableSize": text_size, "_PrelinkKmodInfo": kmod_va})
        entries.append(entry)
        slots += out["slots"]
        report.append(dict(bundle=bundle, header=hex(tail), kmod=hex(kmod_va), slots=len(out["slots"]),
                           segs={n: (hex(a), hex(b)) for n, (a, b) in segs.items()}))
        port.emitted = True
        tail += _align(text_size, 64)
        code_cur = _align(out["segs"]["__TEXT_EXEC"][0] + out["segs"]["__TEXT_EXEC"][1], 16)
        data_end = max(a + b for n, (a, b) in out["segs"].items() if n.startswith("__DATA"))
        data_cur = _align(max(data_end, kmod_va + 0xc4), PAGE)
    if failed:
        raise ValueError(f"改写失败：{failed}")
    patch_plist(k, data, entries, sorted(slots), replaced)
    result = work / "kc.kextport.raw"
    result.write_bytes(data)
    nk = Kernel(result)
    verify_header_chain(nk, expected=[b for _, b, _ in items])
    for s in slots:
        v = struct.unpack("<Q", nk.read(s, 8))[0]
        if not any(x["vm"] <= v < x["vm"] + x["vs"] for x in nk.segs if x["vs"]):
            raise ValueError(f"KASLR 槽 {s:#x} 的值 {v:#x} 不在 KC 里")
    summary = dict(kexts=report, used=dict(code=hex(code_cur - code_lo), data=hex(data_cur - pd_lo),
                                           header=hex(tail - prelink_text_chain(k)[1])),
                   expand={k_: v for k_, v in rep.items() if k_ in "NEPDI"}, replaced=list(replaced),
                   output_kernel=str(result))
    (work / "kextport.json").write_text(json.dumps(summary, indent=1) + "\n")
    return summary
