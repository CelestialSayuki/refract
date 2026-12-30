"""iOS 16 系统代码默认 GPU 是 A11+：两张锁屏壁纸在 A8（AGXMetalA8）上崩溃（共享缓存的改动，位置在给定的缓存里现找）。

天文（AegirPoster，第 45 轮 25 次）：-[CLKUIMetalQuadView initWithFrame:…colorSpace:] 按色彩空间选
CAMetalLayer 像素格式，宽色域分支给 XR 格式（BGRA10_XR / BGRA10_XR_sRGB / BGR10_XR_sRGB），A8 不支持，
-[CAMetalLayer setPixelFormat:] 抛异常。N56 屏幕只有 sRGB：三个 XR 分支改成对应 8 位格式；
NanoUniverse -[NUNIAegirResourceManager] 5 处建渲染管线时颜色附件 0 写死 BGR10_XR_sRGB，同改 BGRA8Unorm_sRGB
（与图层格式一致）。
彩虹（PridePosterExtension，18 次）：粒子 compute 两处 dispatchThreads:(4096,1,1) threadsPerThreadgroup:(32,1,1)，
A8 驱动对非均匀派发抛 "API is not supported"。4096 正好是 32 的倍数，改成等价的
dispatchThreadgroups:(128,1,1) threadsPerThreadgroup:(32,1,1)（选择子用 cache 里唯一化的那份 0x182fe7f17，
70 处引用）。驱动层另有通用补丁（rootfs/agx _nonuniform），这里保留精确等价的改法。
"""
import struct

import numpy as np

from patches.lib.epitaxy import isa

FRAMEWORKS = "/System/Library/PrivateFrameworks/"
WORDS = (           # 镜像，原指令，新指令，应有几处
    (FRAMEWORKS + "ClockKitUI.framework/ClockKitUI", 0xd2804568, 0xd2800a28, 1, "BGR10_XR_sRGB→BGRA8Unorm_sRGB"),
    (FRAMEWORKS + "ClockKitUI.framework/ClockKitUI", 0xd2804528, 0xd2800a28, 1, "BGRA10_XR_sRGB→BGRA8Unorm_sRGB"),
    (FRAMEWORKS + "ClockKitUI.framework/ClockKitUI", 0xd2804508, 0xd2800a08, 1, "BGRA10_XR→BGRA8Unorm"),
    (FRAMEWORKS + "NanoUniverse.framework/NanoUniverse", 0x52804567, 0x52800a27, 5, "管线颜色附件 BGR10_XR_sRGB→BGRA8Unorm_sRGB"),
)
PRIDE = FRAMEWORKS + "PridePoster.framework/PridePoster"
THREADS, GROUPS = b"dispatchThreads:threadsPerThreadgroup:\0", b"dispatchThreadgroups:threadsPerThreadgroup:\0"
POINTER = 0x7ffffffff       # 缓存里的指针带重定位标记，低 35 位是地址


def _section(index, image, segment, name):
    s = index.images[image].sections[(segment, name)]
    return s["vm"], np.frombuffer(index.read(s["vm"], s["size"] & ~7), dtype="<u4")


def _words(index, image, word, count):
    start, text = _section(index, image, "__TEXT", "__text")
    found = [start + 4 * int(i) for i in np.flatnonzero(text == word)]
    if len(found) != count:
        raise ValueError(f"{image}: {word:#x} 有 {len(found)} 处，应为 {count}")
    return found


def strings(index, text):
    """整串（前后都是 NUL）出现的全部地址。"""
    out = []
    for m in index.cache.mappings:
        if m.init_prot & 2 or not m.address:
            continue
        data = index.cache._files[m.path].data
        at, end = data.find(b"\0" + text, m.file_offset, m.file_offset + m.size), m.file_offset + m.size
        while at >= 0:
            out.append(m.address + at + 1 - m.file_offset)
            at = data.find(b"\0" + text, at + 1, end)
    return out


def _selectors(index, *names):
    """选择子在缓存里唯一化后的那份字符串地址：各镜像 __objc_selrefs 指向的那一份。"""
    copies = {name: np.array(strings(index, name), dtype=np.uint64) for name in names}
    found = {name: set() for name in names}
    for image in index.images.values():
        for (_, section), s in image.sections.items():
            if section == "__objc_selrefs" and s["size"]:
                refs = np.frombuffer(index.read(s["vm"], s["size"] & ~7), dtype="<u8") & np.uint64(POINTER)
                for name in names:
                    found[name].update(int(v) for v in refs[np.isin(refs, copies[name])])
    if any(len(v) != 1 for v in found.values()):
        raise ValueError(f"选择子不唯一：{ {k: [hex(x) for x in v] for k, v in found.items()} }")
    return [found[name].pop() for name in names]


def word(value):
    return struct.pack("<I", value)


def pixel_formats(index, words):
    return [(at, word(old), word(new)) for image, old, new, count, _ in words for at in _words(index, image, old, count)]


def cache_edits(index):
    out = pixel_formats(index, WORDS)
    threads, groups = _selectors(index, THREADS, GROUPS)
    for at in _words(index, PRIDE, 0x52820000, 2):              # mov w0, #4096：线程数 → 线程组数 128（每组 32 个不变）
        out.append((at, word(0x52820000), word(0x52801000)))
        code = np.frombuffer(index.read(at, 64), dtype="<u4")
        for i in range(15):
            adrp, add = int(code[i]), int(code[i + 1])
            pc = at + 4 * i
            reg, rd = adrp & 31, add & 31                       # adrp 和 add 用的寄存器不同
            if adrp & 0x9f000000 == 0x90000000 and add & 0xffc00000 == 0x91000000 and add >> 5 & 31 == reg \
                    and isa.adr_target(adrp, pc) + (add >> 10 & 0xfff) == threads:
                out += [(pc, word(adrp), word(isa.adrp(pc, groups, reg))),
                        (pc + 4, word(add), word(isa.add_lo12(groups, rd, reg)))]
                break
        else:
            raise ValueError(f"PridePoster {at:#x} 后面没有 dispatchThreads 选择子")
    return out
