"""给 J71s 的 PCIe 蜂窝和可选音频驱动预留空间。"""
import base64
import struct

import numpy as np

from patches.lib.kc_expand import _adrp_targets, _owned_code, _segments, INTEGER
from patches.lib.kext_layout import prelink_text_chain, verify_header_chain
from patches.lib.kernel import Kernel
from .wlan import ABSOLUTE, SLIDES

DATA = 0x8000
INFO = 0x40000


def reserve(old, path, sizes, *, audio=False):
    # 音频与基带共用一次布局调整。多搬一个 WLAN 头，增加 80 KiB 可执行空间。
    if audio:
        anchor = "com.apple.driver.AppleBCMWLANBusInterfacePCIe"
        grow, code, gap, padding = 0x98000, 0x50000, 0x1C000, 0x11C0
    else:
        anchor = "com.apple.driver.AppleUSBDeviceNCM"
        grow, code, gap, padding = 0x90000, 0x3C000, 0x1C000, 0x280
    segs = {s["name"]: s for s in old.segs}
    pt, te, data, info = (segs[s] for s in ("__PRELINK_TEXT", "__PLK_TEXT_EXEC", "__PRELINK_DATA", "__PRELINK_INFO"))
    start, stop, at = pt["vm"], te["vm"], pt["fo"]
    cut = old.kexts[anchor]["_PrelinkExecutableLoadAddr"]
    heads, tail = prelink_text_chain(old)
    distance = stop - start + gap
    lo = start - grow
    first = cut - distance
    free = tail - distance
    if (start % 0x200000 < grow or stop - cut != code + padding or first - lo < 0x28000
            or start - free < sum(sizes) or pt["fo"] + pt["fs"] != te["fo"]
            or data["fo"] + data["fs"] != info["fo"] or info["fo"] + info["fs"] != len(old.data)
            or any(s["vs"] != s["fs"] or len(s["sections"]) != 1 or s["sections"][0]["size"] != s["vs"]
                   for s in (pt, te, data, info))):
        raise ValueError("J71s 蜂窝驱动布局不匹配")
    split = stop - code
    first_page = (cut + 0xfff) & ~0xfff
    if min(s["addr"] for s in old.ksegments(anchor)[0]["sections"]) < first_page:
        raise ValueError("跨页头包含数据")
    buf = bytearray(old.data[:at]) + bytes(grow) + old.data[at:info["fo"]] + bytes(DATA)
    buf += old.data[info["fo"]:] + bytes(INFO)
    buf[at+first-lo:at+free-lo] = old.read(cut, tail-cut)
    buf[at+cut-lo:at+stop-lo] = bytes(stop-cut)
    for p, name, vm, vs, fo, fs, count in _segments(old.data):
        if fo < at:
            if fo + fs > at:
                raise ValueError("原有内核段越界")
            continue
        addr = vm
        offset = fo + grow
        if name == "__PRELINK_TEXT":
            addr, vs, offset = lo, split - lo, at
        elif name == "__PLK_TEXT_EXEC":
            addr, vs, offset = split, vs + code, offset - code
        elif name == "__PRELINK_DATA":
            vs += DATA
        elif fo >= info["fo"]:
            addr += DATA
            offset += DATA
            if name == "__PRELINK_INFO":
                vs += INFO
        struct.pack_into("<QQQQ", buf, p+24, addr, vs, offset, vs)
        for i in range(count):
            pos = p + 72 + 80 * i + 32
            sec, length, off = struct.unpack_from("<QQI", buf, pos)
            if name == "__PRELINK_TEXT":
                struct.pack_into("<QQI", buf, pos, first, split - first, at + first - lo)
            elif name in ("__PLK_TEXT_EXEC", "__PRELINK_INFO", "__PRELINK_DATA"):
                struct.pack_into("<QQI", buf, pos, addr, vs, offset)
            elif off:
                struct.pack_into("<I", buf, pos+16, off + offset - fo)

    def move(v):
        return v - distance if cut <= v < stop else v

    # 每个扩展占一个完整头槽，最后一个吸收尾部填充。
    cursor = free
    for i, size in enumerate(sorted(sizes)):
        if i == len(sizes)-1:
            size = start - cursor
        pos = at + cursor - lo
        buf[pos:pos+32] = old.read(cut, 32)
        struct.pack_into("<II", buf, pos+16, 2, 88)
        struct.pack_into("<II16sQQQQiiII", buf, pos+32, 25, 72, b"__TEXT", cursor, size, 0, size, 1, 1, 0, 0)
        struct.pack_into("<II", buf, pos+104, 0x1e, 16)
        cursor += size

    # 相对偏移依照各头的新地址计算。原有显示/充电移植使用 KC 绝对文件偏移。
    for name, desc in old.kexts.items():
        head = desc.get("_PrelinkExecutableLoadAddr", 0)
        if head < cut:
            continue
        p = at + move(head) - lo + 32
        for cmd, raw in old.commands(old.offset(head)):
            if cmd == 25:
                count, = struct.unpack_from("<I", raw, 64)
                for field, fmt in [(24, "Q")] + [(104+80*i, "I") for i in range(count)]:
                    va, length, off = struct.unpack_from("<QQ"+fmt, raw, field)
                    if not length:
                        continue
                    if off:
                        if name in ABSOLUTE and off == old.offset(va):
                            off = old.offset(va) + grow + move(va) - va
                        elif off == va - head:
                            off = move(va) - move(head)
                        else:
                            raise ValueError(f"{name} 无法解释的文件偏移 {off:#x}")
                    struct.pack_into("<QQ"+fmt, buf, p+field, move(va), length, off)
            p += len(raw)

    # 旧代码 VA 不变。仅重定位指向已搬移只读数据页的 ADRP。
    for addr, end in _owned_code(old):
        words = np.frombuffer(buf, dtype="<u4", count=(end-addr)//4, offset=old.offset(addr)+grow)
        mask, pages = _adrp_targets(words, addr)
        for index in np.flatnonzero(mask & (pages >= first_page-addr) & (pages < stop-addr)):
            word = int(words[index])
            imm = ((((word >> 5) & 0x7ffff) << 2) | ((word >> 29) & 3)) - (distance >> 12)
            words[index] = (word & 0x9f00001f) | ((imm & 3) << 29) | (((imm >> 2) & 0x7ffff) << 5)
        del words
    slots = old.slide_slots()
    kmods = [v["_PrelinkKmodInfo"] + 0x9c for v in old.kexts.values() if v.get("_PrelinkKmodInfo")]
    for loc in slots + kmods:
        if start <= loc < stop:
            raise ValueError("J71s 只读头区出现指针槽")
        p = old.offset(loc) + (grow if old.offset(loc) >= at else 0)
        v, = struct.unpack_from("<Q", buf, p)
        if cut <= v < stop:
            struct.pack_into("<Q", buf, p, move(v))
    blob = struct.pack(f"<{len(slots)+1}I", len(slots), *(v-lo for v in slots))
    xml = old.xml.replace(base64.b64encode(old.info[SLIDES]), base64.b64encode(blob))
    def adjust(match):
        value = int(match[2], 0)
        if move(value) == value:
            return match[0]
        return match[1] + (b"0x%x" if match[2].startswith(b"0x") else b"%d") % move(value) + match[3]
    xml = INTEGER.sub(adjust, xml)
    pos = info["fo"] + grow + DATA
    buf[pos:] = xml.ljust(info["fs"]+INFO, b"\0")
    path.write_bytes(buf)
    new = Kernel(path)
    headers = verify_header_chain(new)
    if (len(headers) != len(heads)+len(sizes) or new.slide_slots() != slots
            or any(new.kexts[name].get("_PrelinkExecutableLoadAddr") != move(v["_PrelinkExecutableLoadAddr"])
                   for name,v in old.kexts.items() if "_PrelinkExecutableLoadAddr" in v)):
        raise ValueError("预留基带驱动后扩展头或引用位置不符")
    for a, end, name in old.claims():
        if name.startswith("com.apple.kec.corecrypto/") and old.read(a, end-a) != new.read(a, end-a):
            raise ValueError("核心加密组件必须原样保留")
