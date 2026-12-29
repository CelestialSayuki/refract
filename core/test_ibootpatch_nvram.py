"""iBoot64Patcher -n 找错 setenv 白名单时的纠正（core/ibootpatch.fix_nvram_unlock），用合成的 iBEC。"""
import struct
import unittest

from core.ibootpatch import _RET0, fix_nvram_unlock

BASE, WRONG, RIGHT, SECOND, THIRD, TABLE, NAMES = 0x870000000, 0x400, 0x500, 0x580, 0x600, 0x800, 0x900
PROLOGUE = struct.pack("<4I", 0xA9BD57F6, 0xA9014FF4, 0xA9027BFD, 0x910083FD)


def image():
    data = bytearray(0x1000)
    data[0x300:0x308] = struct.pack("<Q", BASE)
    for at in (WRONG, RIGHT, SECOND, THIRD):
        data[at:at + 16] = PROLOGUE
    delta = TABLE - (RIGHT + 0x1C)
    data[RIGHT + 0x1C:RIGHT + 0x20] = struct.pack("<I", 0x10000016 | (delta >> 2) << 5 | (delta & 3) << 29)   # adr x22
    at = NAMES
    for i, name in enumerate((b"auto-boot", b"boot-args", b"debug-uarts")):
        data[TABLE + 8 * i:TABLE + 8 * i + 8] = struct.pack("<Q", BASE + at)
        data[at:at + len(name)] = name
        at += len(name) + 1
    return bytes(data)


def returning_zero(data, *functions):
    out = bytearray(data)
    for at in functions:
        out[at:at + 8] = _RET0
    return bytes(out)


class NvramUnlock(unittest.TestCase):
    def test_wrong_function_is_restored(self):
        data = image()
        self.assertEqual(fix_nvram_unlock(data, returning_zero(data, WRONG, SECOND, THIRD)),
                         returning_zero(data, RIGHT, SECOND, THIRD))
        # 别的补丁只改了 ret 前面那一条，不算在三个函数里
        sigcheck = data[:0xA00] + b"\xe0\x03\x88\x9a" + _RET0[4:] + data[0xA08:]
        self.assertEqual(fix_nvram_unlock(sigcheck, returning_zero(sigcheck, WRONG, SECOND, THIRD, 0xA00)),
                         returning_zero(sigcheck, RIGHT, SECOND, THIRD, 0xA00))

    def test_correct_patch_is_untouched(self):
        data = image()
        good = returning_zero(data, RIGHT, SECOND, THIRD)
        self.assertEqual(fix_nvram_unlock(data, good), good)

    def test_anything_else_is_untouched(self):
        data = image()
        for functions in ((SECOND, THIRD), (WRONG,), ()):
            patched = returning_zero(data, *functions)
            self.assertEqual(fix_nvram_unlock(data, patched), patched)
        unknown = data.replace(b"debug-uarts", b"debug-other")
        patched = returning_zero(unknown, WRONG, SECOND, THIRD)
        self.assertEqual(fix_nvram_unlock(unknown, patched), patched)


if __name__ == "__main__":
    unittest.main()
