"""hid_activity：指令上移一格后目标不变，空出的两格把生物识别事件的电源策略从"点亮屏幕"改成"亮着才算活动"。"""
import struct
import unittest

from patches.system.macos12.impl.rootfs import hid_activity as h


def target(word, pc):
    """bl / ldr 字面量 / adr 指向的地址；其他指令返回原字。"""
    def signed(value, bits):
        return value - (1 << bits) if value >> bits - 1 else value
    if word >> 26 == 0x25:
        return "bl", pc + 4 * signed(word & 0x3FFFFFF, 26)
    if word & 0xFF000000 == 0x58000000:
        return "ldr", word & 31, pc + 4 * signed(word >> 5 & 0x7FFFF, 19)
    if word & 0x9F000000 == 0x10000000:
        return "adr", word & 31, pc + signed((word >> 5 & 0x7FFFF) << 2 | word >> 29 & 3, 21)
    return word


class HidActivity(unittest.TestCase):
    def test_moved_instructions_keep_their_targets(self):
        for i, word in enumerate(h.OLD[1:-1], 1):
            pc = h.FIRST + 4 * i
            self.assertEqual(target(h.NEW[i - 1], pc - 4), target(word, pc))
        self.assertEqual(h.NEW[-2:], h.TAIL)
        self.assertEqual({h.OLD[0], h.OLD[-1]}, {0xD503201F})

    def test_other_versions_are_refused(self):
        data = bytearray(h.FIRST + 4 * len(h.OLD))
        struct.pack_into(f"<{len(h.OLD)}I", data, h.FIRST, *h.OLD)
        h.session_filter(data)
        self.assertEqual(struct.unpack_from(f"<{len(h.NEW)}I", data, h.FIRST), h.NEW)
        with self.assertRaises(ValueError):
            h.session_filter(data)


if __name__ == "__main__":
    unittest.main()
