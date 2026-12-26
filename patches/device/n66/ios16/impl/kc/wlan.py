"""N66 19H422 的完整原厂 WLAN 配套扩展，使用 J71s 的 IOKit 和 IOImageLoader。"""
import base64
import struct

from patches.device.t7000.ios16.impl.kc.transplant import align
from patches.device.t7000.ios16.impl.kc.transplant import apply as linker
from patches.device.t7000.ios16.impl.kc.transplant.core import KC
from patches.lib.kc_expand import _segments
from patches.lib.kernel import Kernel
from patches.lib.kext_layout import verify_header_chain

NATIVE = "com.apple.driver.AppleBCMWLANFirmware.Hashstore"
IPAD = "com.apple.driver.BCMWLANFirmware4355.Hashstore"
LOADER = "com.apple.driver.IOImageLoader"
GROW = 0x10000
TEXT = 0xA000
SLIDES = "_PrelinkLinkKASLROffsets"
ABSOLUTE = ("com.apple.driver.AppleChestnutDisplayPMU", "com.apple.driver.ApplePinotLCD",
            "com.apple.driver.AppleSN2400Charger")


def reserve(old, path):
    """在最低段前端留 24 KiB 只读常量、40 KiB 扩展头。原有代码、数据和头均不搬 VA。"""
    pt = next(s for s in old.segs if s["name"] == "__PRELINK_TEXT")
    vm, size, start = pt["vm"], pt["vs"], pt["fo"]
    sec, = pt["sections"]
    if (vm != min(s["vm"] for s in old.segs if s["vs"]) or vm % 0x200000 < GROW
            or size != pt["fs"] or pt["prot"] != 1
            or (sec["name"], sec["addr"], sec["size"], sec["offset"]) != ("__text", vm, size, start)):
        raise ValueError("J71s 只读预链接段布局不符")
    headers = verify_header_chain(old)
    data = bytearray(old.data[:start]) + bytes(GROW) + old.data[start:]
    info = next(s for s in old.segs if s["name"] == "__PRELINK_INFO")
    section, = info["sections"]
    if (info["fo"] + info["fs"] != len(old.data) or info["vs"] != info["fs"]
            or section["size"] != info["fs"] or section["addr"] != info["vm"]):
        raise ValueError("J71s 预链接字典不在末尾")
    data.extend(bytes(0x4000))
    for p, name, addr, vs, fo, fs, count in _segments(old.data):
        if name == "__PRELINK_TEXT":
            struct.pack_into("<QQQQ", data, p + 24, vm - GROW, size + GROW, start, size + GROW)
            struct.pack_into("<QQI", data, p + 72 + 32, vm - TEXT, size + TEXT, start + GROW - TEXT)
        elif fo >= start:
            struct.pack_into("<Q", data, p + 40, fo + GROW)
            if name == "__PRELINK_INFO":
                for field in (32, 48, 72 + 40):
                    struct.pack_into("<Q", data, p + field, fs + 0x4000)
            for i in range(count):
                pos = p + 72 + i * 80 + 48
                offset, = struct.unpack_from("<I", data, pos)
                if offset:
                    struct.pack_into("<I", data, pos, offset + GROW)
        elif fo + fs > start:
            raise ValueError(f"扩展区与 {name} 重叠")

    # 原生扩展使用相对自身头的偏移。仅重算已移植扩展使用的 KC 绝对文件偏移。
    for bundle in ABSOLUTE:
        if bundle not in old.kexts:
            continue
        head = old.kexts[bundle]["_PrelinkExecutableLoadAddr"]
        pos = old.offset(head) + GROW + 32
        for cmd, raw in old.commands(old.offset(head)):
            if cmd == 0x19:
                count, = struct.unpack_from("<I", raw, 64)
                for field, fmt in [(24, "Q")] + [(104 + 80 * i, "I") for i in range(count)]:
                    addr, length, off = struct.unpack_from("<QQ" + fmt, raw, field)
                    if length and off >= start and off != addr - head and off == old.offset(addr):
                        struct.pack_into("<" + fmt, data, pos + field + 16, off + GROW)
            pos += len(raw)

    # 链接器会用完整原厂头覆盖这个空槽。
    pos = start + GROW - TEXT
    data[pos:pos+32] = old.read(vm, 32)
    struct.pack_into("<II", data, pos + 16, 2, 88)
    struct.pack_into("<II16sQQQQiiII", data, pos + 32, 25, 72, b"__TEXT", vm - TEXT, TEXT, 0, TEXT, 1, 1, 0, 0)
    struct.pack_into("<II", data, pos + 104, 0x1e, 16)
    # slide 表相对于 __PRELINK_TEXT 段首，所有既有指针位置必须保持不变。
    slots = old.slide_slots()
    blob = struct.pack(f"<{len(slots)+1}I", len(slots), *(x - vm + GROW for x in slots))
    before = base64.b64encode(old.info[SLIDES])
    if old.xml.count(before) != 1:
        raise ValueError("J71s slide 表不唯一")
    pos = info["fo"] + GROW
    data[pos:pos+len(old.xml)] = old.xml.replace(before, base64.b64encode(blob))
    path.write_bytes(data)
    new = Kernel(path)
    if (new.kexts != old.kexts or new.slide_slots() != slots or verify_header_chain(new)[1:] != headers
            or linker.header_slots(new) != [(vm - TEXT, TEXT, TEXT)]):
        raise ValueError("预留 WLAN 扩展后原有驱动、头链或指针位置变化")


def _calls(kc, name):
    return sorted(v for v in linker.imports(kc, name)[0] if kc.owner(v)[:2] == (LOADER, "__TEXT_EXEC"))


def install(source, art, work, *, reserved=False):
    target = art if reserved else work / "wlan-layout.raw"
    out = work / "wlan.raw"
    if not reserved:
        reserve(Kernel(art), target)
    native, ipad = KC(source, work), KC(target, work)
    # 两个短函数无法仅凭指令签名区分。按两边整个函数序列对齐，再核对 iPad 同类驱动的调用集合。
    src, dst = _calls(native, NATIVE), _calls(ipad, IPAD)
    pairs = {x: y for x, size, y, kind in align.function_map(native, ipad, LOADER) if kind == "same"}
    if len(src) != 10 or len(dst) != 10 or [pairs.get(v) for v in src[:2]] != dst[:2]:
        raise ValueError("IOImageLoader 短函数不匹配")
    # 下方逐项比对这十个调用的目标，其他模块仍由链接器拒绝未核对的映射。
    verified = dict.fromkeys(src, "与 iPad 同类驱动的 IOImageLoader 调用逐项比对")
    verified[LOADER, "__TEXT_EXEC"] = "跨版本函数大小变化，按调用目标逐项比对"
    report = linker.transplant_kext(ipad, native, NATIVE, out, cache_dir=work, const_prefix=True,
                                    overrides=dict(zip(src[:2], dst[:2])), verified_weak=verified)
    linked = {r["address"]: r["target"] for r in report["externals"]}
    if [linked[x] for x in src] != dst:
        raise ValueError("IOImageLoader 导入与原厂驱动不符")
    final = Kernel(out)
    # 固件清单和字符串均不参与重定位，必须逐字节保留。原有 4355 扩展也保持原状。
    def resources(kernel):
        seg = next(s for s in kernel.ksegments(NATIVE) if s["name"] == "__TEXT")
        return {s["name"]: kernel.read(s["addr"], s["size"]) for s in seg["sections"]}
    stock = resources(native.k)
    if (set(stock) != {"__const", "__cstring"} or resources(final) != stock
            or final.kexts[NATIVE]["IOKitPersonalities"] != native.k.kexts[NATIVE]["IOKitPersonalities"]):
        raise ValueError("原机 WLAN 资源或匹配项变化")
    return out, report["verify"]


def verify(art, raw, *, reserved=False):
    """从最终产物回查原有扩展与新增段的权限，不允许改写既有驱动内容。"""
    old, new = Kernel(art), Kernel(raw)
    if NATIVE not in new.kexts:
        raise ValueError("最终内核缺少 N66 WLAN 扩展")
    chain = verify_header_chain(new, [NATIVE])
    if (set(new.kexts) != set(old.kexts) | {NATIVE} or IPAD not in new.kexts
            or (chain if reserved else chain[1:]) != verify_header_chain(old)
            or new.slide_slots()[:len(old.slide_slots())] != old.slide_slots()):
        raise ValueError("WLAN 头链、扩展集合或已有指针位置不符")
    for seg in new.ksegments(NATIVE):
        if not seg["vs"]:
            continue
        host, = [s for s in new.segs if s["vm"] <= seg["vm"] and
                 seg["vm"] + seg["vs"] <= s["vm"] + s["fs"]]
        if host["prot"] != seg["prot"]:
            raise ValueError(f"WLAN 段权限不符：{seg['name']}")
    for start, end, owner in old.claims():
        before, after = old.read(start, end - start), new.read(start, end - start)
        if before == after:
            continue
        bundle, segment = owner.split("/", 1)
        if segment != "__TEXT" or bundle not in ABSOLUTE:
            raise ValueError(f"原有驱动内容变化：{owner}")
        header = 32 + struct.unpack_from("<I", before, 20)[0]
        if before[header:] != after[header:]:
            raise ValueError(f"原有驱动常量变化：{owner}")
        for s in new.ksegments(bundle):
            if s["vs"] and s["fo"] != new.offset(s["vm"]):
                raise ValueError(f"原有驱动段偏移不符：{owner}")
            for sec in s["sections"]:
                if sec["offset"] and sec["size"] and sec["offset"] != new.offset(sec["addr"]):
                    raise ValueError(f"原有驱动节偏移不符：{owner}")
