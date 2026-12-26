"""内核版本串：编译时间改成这次 KC 重组的时间，分支 RELEASE_ARM64_<芯片> 改成 REFRACT_ARM64_<芯片>。
芯片取设备原机官方内核串里的写法（J81 官方写 T7000，不管硬件是 T7001）：设备配置有 `kernel_chip` 就用它（J72 的 13 内核底子是 A8 的，串里是 T7000，要改成 S5L8960X），没有就沿用内核里原有的。

内核里这个串有两份相邻的拷贝：前一份没有任何引用（代码 adrp/adr、数据指针、符号表都查过），后一份是 `version`。
后一份就地改写，芯片名比原来长时吃掉它后面的对齐零字节；还不够就把串首往前挪进死拷贝，引用（代码 adr、adrp+add，数据指针，符号表）一起改。
前一份是死拷贝，整份清零。
"""
import re
import struct
import time

import numpy as np

VERSION = re.compile(rb"Darwin Kernel Version [0-9.]+: [A-Z][a-z]{2} [A-Z][a-z]{2} [ 0-9][0-9] [0-9:]{8} [A-Z]{3,5} [0-9]{4}"
                     rb"; root:xnu-[^/\0]+/RELEASE_ARM64_\w+")
OLD = re.compile(rb"(Darwin Kernel Version [0-9.]+: )[^;]+(; root:xnu-[^/\0]+/)RELEASE_ARM64_(\w+)")


def _move_references(src, data, offset, shift):
    """指向文件偏移 offset 的引用都往前挪 shift 字节。"""
    from patches.lib.epitaxy import isa
    from patches.lib.kernel.image import Kernel
    kernel, count = Kernel(src), 0
    old = next(s["vm"] + offset - s["fo"] for s in kernel.segs if s["fo"] <= offset < s["fo"] + s["fs"])
    pointer = np.frombuffer(struct.pack("<Q", old), "<u4")
    for s in kernel.segs:
        words = np.frombuffer(bytes(kernel.data), "<u4", s["fs"] // 4, s["fo"]).astype(np.int64)
        for i in np.nonzero((words[:-1] == pointer[0]) & (words[1:] == pointer[1]))[0].tolist():
            struct.pack_into("<Q", data, s["fo"] + 4 * i, old - shift)
            count += 1
        if "TEXT" not in s["name"] or s["name"] == "__TEXT":
            continue
        for i in np.nonzero((words & 0x1f000000) == 0x10000000)[0].tolist():          # adr、adrp
            at, word = s["vm"] + 4 * i, int(words[i])
            imm = word >> 29 & 3 | (word >> 5 & 0x7ffff) << 2
            imm -= (imm & 1 << 20) << 1
            if not word >> 31:
                if at + imm == old:
                    struct.pack_into("<I", data, s["fo"] + 4 * i, isa.adr(at, old - shift, word & 31))
                    count += 1
            elif i + 1 < len(words) and (at & ~0xfff) + (imm << 12) == old & ~0xfff:
                add = int(words[i + 1])
                if add & 0xffc00000 == 0x91000000 and add >> 5 & 31 == word & 31 and add >> 10 & 0xfff == old & 0xfff:
                    if (old - shift) >> 12 != old >> 12:
                        raise ValueError("版本串往前挪会跨页")
                    struct.pack_into("<I", data, s["fo"] + 4 * i + 4, add - (shift << 10))
                    count += 1
    if not count:
        raise ValueError("没找到版本串的引用")


def stamp(src, dst, chip=None, now=None):
    """读 src 的 raw 内核，改写版本串后写到 dst；返回版本串。"""
    data = bytearray(open(src, "rb").read())
    when = time.localtime(now)
    if len(time.strftime("%Z", when)) != 3:      # 时区缩写不是 3 个字母会撑长日期字段：改用 UTC
        when = time.gmtime(now)
    date = time.strftime("%a %b %e %H:%M:%S %Z %Y", when).encode()
    copies = [m for m in VERSION.finditer(bytes(data))]
    if not copies or len(copies) > 2:
        raise ValueError(f"内核里的版本串有 {len(copies)} 份，只认 1~2 份")
    live = copies[-1]
    head, root, old_chip = OLD.match(live.group()).groups()
    end = live.end()
    room = len(data[end:end + 64]) - len(data[end:end + 64].lstrip(b"\0"))   # 串尾 NUL 起的连续零字节
    name = chip.upper().encode() if chip else old_chip
    new = head + date + root + b"REFRACT_ARM64_" + name
    shift = max(0, len(new) + 1 - len(live.group()) - room)
    if shift > sum(len(m.group()) for m in copies[:-1]):
        raise ValueError(f"版本串 {len(new)} 字节放不下：原 {len(live.group())} 字节，后面只有 {room} 个零字节")
    for dead in copies[:-1]:
        if dead.end() + 1 != live.start():
            raise ValueError("两份版本串不相邻，不能确定哪份是死拷贝")
        data[dead.start():dead.end() + 1] = bytes(dead.end() + 1 - dead.start())
    if shift:
        _move_references(src, data, live.start(), shift)
    start = live.start() - shift
    data[start:start + len(new) + 1] = new + b"\0"
    open(dst, "wb").write(data)
    return new.decode()
