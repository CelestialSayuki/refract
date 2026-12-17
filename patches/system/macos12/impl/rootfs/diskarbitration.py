"""diskarbitrationd 只对三块固件裸分区不弹"磁盘不可读"，其他盘照旧提示。

设备上有三块没有文件系统的内部裸分区：Apple Firmware Media（disk2）、Apple LLB Media（disk3）、
Apple PanicLog Media（disk4）。diskarbitrationd 用 udf/apfs/hfs/cd9660/msdos/exfat 逐个探测都失败，
console user 一出现（登录）就在用户变化的回调里对每个"所在物理单元没有可读分区"的盘调 DADialogShowDeviceUnreadable
（0x100003DE4，日志 "disk is not readable %@"），DiskArbitrationAgent → UserNotificationCenter 弹出
"您插入的磁盘不可读"，每次开机一次。全进程只有一处调用（0x100012CCC）。

做法：调用点改成 bl cave。cave 先取盘的 DAMediaName（0x10000531C 即 DADiskGetDescription：取描述字典后尾调
CFDictionaryGetValue；键用二进制自带的 CFSTR("DAMediaName")，0x10001E190），CFStringGetCString 成 UTF-8，
与三个名字逐字节比较，相等就直接返回（不弹），否则 tail call 原来的弹窗函数。别的盘（U 盘等）照旧弹。
cave 放在装载命令之后、__text 之前的零区（0x100000C00），栈上开 0x60 字节（64 字节缓冲）。
"""
import struct

BASE = 0x100000000
CALL = 0x100012CCC                  # bl DADialogShowDeviceUnreadable
CALL_OLD = 0x97FFC446
DIALOG = 0x100003DE4
GET_DESC = 0x10000531C              # DADiskGetDescription(disk, key)
GET_CSTRING = 0x1000182B4           # CFStringGetCString 的桩
KEY = 0x10001E190                   # CFSTR("DAMediaName")
CAVE = 0x100000C00
NOP = 0xD503201F

# cave 代码（clang 汇编，见上；占位 nop 在 PLACEHOLDERS 里补）
WORDS = [
    0xA9BA7BFD, 0x910003FD, 0xF9000BF3, 0xAA0003F3, 0xD503201F, 0xD503201F, 0xD503201F, 0xB4000300,
    0x910083E1, 0xD2800802, 0x52802003, 0x72A10003, 0xD503201F, 0x34000240, 0x100002A2, 0x39400044,
    0x340001E4, 0x910083E0, 0x38401405, 0x38401446, 0x6B0600BF, 0x54000061, 0x35FFFF85, 0x14000005,
    0x34FFFEE6, 0x38401446, 0x35FFFFE6, 0x17FFFFF4, 0xF9400BF3, 0xA8C67BFD, 0xD65F03C0, 0xAA1303E0,
    0xF9400BF3, 0xA8C67BFD, 0xD503201F,
]
NAMES = b"Apple Firmware Media\0Apple LLB Media\0Apple PanicLog Media\0\0"
PLACEHOLDERS = {0x10: "adrp", 0x14: "add", 0x18: "get_desc", 0x30: "get_cstring", 0x88: "dialog"}   # cave 内偏移


def _bl(pc, target):
    return 0x94000000 | (((target - pc) >> 2) & 0x3FFFFFF)


def _b(pc, target):
    return 0x14000000 | (((target - pc) >> 2) & 0x3FFFFFF)


def _cave():
    words = list(WORDS)
    pages = ((KEY & ~0xFFF) - ((CAVE + 0x10) & ~0xFFF)) >> 12
    patched = {
        0x10: 0x90000000 | ((pages & 3) << 29) | (((pages >> 2) & 0x7FFFF) << 5) | 1,        # adrp x1, KEY 页
        0x14: 0x91000000 | ((KEY & 0xFFF) << 10) | (1 << 5) | 1,                               # add x1, x1, KEY 页内偏移
        0x18: _bl(CAVE + 0x18, GET_DESC),
        0x30: _bl(CAVE + 0x30, GET_CSTRING),
        0x88: _b(CAVE + 0x88, DIALOG),
    }
    for offset, word in patched.items():
        if words[offset // 4] != NOP:
            raise ValueError("diskarbitrationd cave 占位不是 nop")
        words[offset // 4] = word
    # strtab 在 0x8C（4 字节对齐）：代码 + 字符串
    return struct.pack(f"<{len(words)}I", *words[:0x8C // 4]) + NAMES


def diskarbitrationd(data):
    word, = struct.unpack_from("<I", data, CALL - BASE)
    if word == _bl(CALL, CAVE):
        return                                              # 已打过
    if word != CALL_OLD:
        raise ValueError("diskarbitrationd 不是 21G115 版本")
    cave = _cave()
    if any(data[CAVE - BASE:CAVE - BASE + len(cave)]):
        raise ValueError("diskarbitrationd cave 区域不是全零")
    data[CAVE - BASE:CAVE - BASE + len(cave)] = cave
    struct.pack_into("<I", data, CALL - BASE, _bl(CALL, CAVE))


FIXUPS = {"usr/libexec/diskarbitrationd": diskarbitrationd}
