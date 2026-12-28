"""J81 的 dyld 共享缓存补丁：AVGestalt 机型表、壁纸的 GPU 兼容。位置在给定的缓存里现找，不写死地址。

J81 比 N56 少两项：Telephony（Wi-Fi 机型没有基带）；CoreLocation / CoreMotion（16.7.16 的机型表里 J81 还在：
枚举 0x3b，provider 0x17，能力 0x10a03001，和 locationd 一致）。

- AVGestalt：16 删了 "J81-J82" 一项，查不到机型时相机 App 只剩前置、没有录像。借 iPad 5 的一项（同为 800 万像素、
  没有闪光灯和防抖），名字改成 J81，和 15.8.8 里 J81 自己的值不同的四个改回去，16 新增的键保留 iPad 5 的。
- GPU：同 t7000/ios16 的 gpu_compat（A8 系列不支持 XR 像素格式、非均匀线程组）。
"""
import struct

import numpy as np

from patches.lib.epitaxy import isa

FRAMEWORKS = "/System/Library/PrivateFrameworks/"
AVF = FRAMEWORKS + "AVFCapture.framework/AVFCapture"
OLD_NAME = b"J71s-J72s-J71t-J72t\0"
FEATURES = (        # 特性表内偏移，iPad 5 的值，J81 在 15.8.8 的值
    (0x02, 1, 0, "CameraFrontFlashCapability"),
    (0x31, 0, 1, "FrontFacingCameraBurstCapability"),
    (0x3f, 1, 0, "PipelinedStillImageProcessingCapability"),
    (0x50, 1, 0, "SupportsIrisCapture"),
)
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


def _strings(index, text):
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
    copies = {name: np.array(_strings(index, name), dtype=np.uint64) for name in names}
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


def avgestalt(index, model="J81"):
    name, = [a for a in _strings(index, OLD_NAME) if index.section_at(a) and index.section_at(a)[0].path == AVF]
    s = index.images[AVF].sections[("__DATA_CONST", "__const")]
    table = np.frombuffer(index.read(s["vm"], s["size"] & ~7), dtype="<u8") & np.uint64(POINTER)
    row, = np.flatnonzero(table == name)
    features = int(table[row + 1])
    new = OLD_NAME.replace(b"J71s", model.encode()).ljust(len(OLD_NAME), b"\0")
    return [(name, OLD_NAME, new, "_devices 名字")] + [
        (features + at, bytes([old]), bytes([value]), note) for at, old, value, note in FEATURES]


def gpu_compat(index):
    word = lambda w: struct.pack("<I", w)
    out = [(at, word(old), word(new), note) for image, old, new, count, note in WORDS
           for at in _words(index, image, old, count)]
    threads, groups = _selectors(index, THREADS, GROUPS)
    for at in _words(index, PRIDE, 0x52820000, 2):              # mov w0, #4096：线程数 → 线程组数 128（每组 32 个不变）
        out.append((at, word(0x52820000), word(0x52801000), "PridePoster 线程数 4096 → 线程组数 128"))
        code = np.frombuffer(index.read(at, 64), dtype="<u4")
        for i in range(15):
            adrp, add = int(code[i]), int(code[i + 1])
            pc = at + 4 * i
            reg, rd = adrp & 31, add & 31                       # adrp 和 add 用的寄存器不同
            if adrp & 0x9f000000 == 0x90000000 and add & 0xffc00000 == 0x91000000 and add >> 5 & 31 == reg \
                    and isa.adr_target(adrp, pc) + (add >> 10 & 0xfff) == threads:
                out += [(pc, word(adrp), word(isa.adrp(pc, groups, reg)), "PridePoster 选择子 → dispatchThreadgroups:"),
                        (pc + 4, word(add), word(isa.add_lo12(groups, rd, reg)), "同上")]
                break
        else:
            raise ValueError(f"PridePoster {at:#x} 后面没有 dispatchThreads 选择子")
    return out


class Edits:
    """按地址记的一组补丁，接口同 t7000/ios16 的 avgestalt 等模块（dsc_resign / dsc_deploy 用）。"""

    def __init__(self, name, edits):
        self.__name__, self.edits = name, edits

    def file_edits(self, data, model=None):
        """给一个子缓存文件的字节，返回落在它映射里的 [(文件偏移, 旧, 新)]。"""
        off, count = struct.unpack_from("<II", data, 0x10)
        maps = [struct.unpack_from("<QQQ", data, off + 32 * i) for i in range(count)]
        return [(fileoff + va - address, old, new) for va, old, new, _ in self.edits
                for address, size, fileoff in maps if address <= va and va + len(old) <= address + size]

    def apply(self, data, model=None):
        edits = self.file_edits(data)
        for pos, old, new in edits:
            if data[pos:pos + len(old)] != old:
                raise ValueError(f"dyld cache {pos:#x}: 内容不是预期的原值")
            data[pos:pos + len(new)] = new
        return len(edits)


def modules(cache_path, model="J81"):
    from patches.lib.userland.dsc_derive.cache import CacheIndex
    with CacheIndex(cache_path) as index:
        return [Edits("avgestalt", avgestalt(index, model)), Edits("gpu_compat", gpu_compat(index))]
