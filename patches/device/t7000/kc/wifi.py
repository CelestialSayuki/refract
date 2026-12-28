"""Wi-Fi：把内核固件哈希表里 B1 三件套（trx / clmb / txcb）的摘要和长度换成原机固件的，镜像校验照常做。13～16 共用。

哈希表在 Hashstore kext 的只读数据里：头 +0x20 项数、+0x28 指针数组；每项 (键, 值)，键是文件路径的 SHA-256，
值 (摘要, 标志, 长度, 附加)。值可能几个文件共用，所以各写一份新的，只改这一项的指针。
各版内核里 barbera（N56）、tempranillo（N61）两个名字都有；barbera 一并换成板上的，N61 的 13 按这个名字查。
"""
import hashlib
import struct
from pathlib import Path

from core.patch import Patch
from patches.lib.model import hw
from patches.lib.kernel.image import Kernel
from patches.lib.epitaxy.emit import add_slots

BUNDLE = "com.apple.driver.AppleBCMWLANFirmware.Hashstore"
HOST = "__PLK_DATA_CONST"
MAGIC = struct.pack("<Q", 0x68617368)
RECORD = 0x40                               # 值 0x18，摘要 4+32


def entries(kernel):
    """{键: 该项地址}"""
    const = next(s for s in kernel.ksegments(BUNDLE) if s["name"] == "__DATA_CONST")
    raw = kernel.read(const["vm"], const["vs"])
    hits = [i for i in range(0, len(raw) - 7, 8) if raw[i:i + 8] == MAGIC]
    if len(hits) != 1:
        raise ValueError(f"固件哈希表头不唯一：{hits}")
    count, array = struct.unpack("<QQ", kernel.read(const["vm"] + hits[0] + 0x10, 16))
    out = {}
    for entry in struct.unpack(f"<{count}Q", kernel.read(array, 8 * count)):
        out[kernel.read(struct.unpack("<Q", kernel.read(entry, 8))[0] + 4, 32)] = entry
    return out


def tail(kernel, size):
    """HOST 末尾没人占的空间：所有 kext、非零字节、指针槽之后。"""
    host = next(s for s in kernel.segs if s["name"] == HOST)
    start, end = host["vm"], host["vm"] + host["fs"]
    used = max([start + len(kernel.read(start, host["fs"]).rstrip(b"\0"))] + [b for a, b, _ in kernel.claims() if a < end and start < b]
               + [a + 8 for a in kernel.slide_slots() if start <= a < end])
    at = (used + 15) & ~15
    if at + size > end:
        raise ValueError(f"{HOST} 末尾放不下 Wi-Fi 固件摘要")
    return at


def adapt(kernel, firmware, prefix):
    """返回 (新内核字节, 报告)。firmware 目录下是原机的 C-4345__s-B1/<prefix>.*。"""
    index, native = entries(kernel), set(kernel.slide_slots())
    names = [(name, ext) for name in dict.fromkeys((prefix, "barbera")) for ext in ("trx", "clmb", "txcb")]
    at, data, slots, edits = tail(kernel, RECORD * len(names)), bytearray(kernel.data), [], {}
    for name, ext in names:
        entry = index[hashlib.sha256(f"C-4345__s-B1/{name}.{ext}".encode()).digest()]
        blob = (Path(firmware) / f"C-4345__s-B1/{prefix}.{ext}").read_bytes()
        digest = hashlib.sha256(blob).digest()
        _, flags, _, extra = struct.unpack("<QIIQ", kernel.read(struct.unpack("<Q", kernel.read(entry + 8, 8))[0], 24))
        if entry + 8 not in native:
            raise ValueError(f"{name}.{ext} 的指针不在 KASLR 表里")
        record = struct.pack("<QIIQI32s", at + 0x18, flags, len(blob), extra, 32, digest)
        data[kernel.offset(at):kernel.offset(at) + len(record)] = record
        struct.pack_into("<Q", data, kernel.offset(entry + 8), at)
        slots += [at, at + 0x10] if extra else [at]
        edits[f"{name}.{ext}"] = dict(sha256=digest.hex(), bytes=len(blob), at=hex(at))
        at += RECORD
    add_slots(kernel, data, slots)
    return data, edits


class Wifi(Patch):
    id = "kc.wifi"
    layer = "kc"
    feature = "wifi"
    versions = ("ios13", "ios14", "ios15")          # 16 的 Wi-Fi 是另搬的驱动（ios16/kc/wlan_4345.py）
    requires = ("kc.base",)
    after = ("kc.native_drivers",)
    note = "Wi-Fi B1 固件适配"

    def apply(self, ctx, art):
        data, ctx.patch_reports[self.id] = adapt(Kernel(art), ctx.native_firmware("wifi"), hw(ctx)["wifi_firmware"])
        out = Path(ctx.wk("kc.wifi.raw"))
        out.write_bytes(data)
        return str(out)
