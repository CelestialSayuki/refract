"""J81 macOS 12：kc.jit_sharing 的原字节校验、代码洞里的指令。"""
import struct
import unittest

from patches.device.t7001.macos12.kc import jit_sharing, multiple_jit


class FakeKernel:
    """三处站点各给一段 64 字节的内存，按地址换算成偏移。"""
    CAVE = 0xfffffff005ab21b0
    BASES = (jit_sharing.SHARE, jit_sharing.ENTER, CAVE)

    def offset(self, va, size=1):
        for i, base in enumerate(self.BASES):
            if base <= va and va + size <= base + 64:
                return 64 * i + va - base
        raise ValueError(f"{va:#x}")


def target(pc, word):
    assert word >> 26 == 5, f"{word:#x} 不是 b"
    return pc + 4 * ((word & 0x3FFFFFF) - ((word & 0x2000000) << 1))


class JitSharing(unittest.TestCase):
    def image(self, share=jit_sharing.SHARE_WORDS, enter=jit_sharing.ENTER_WORDS):
        data = bytearray(192)
        struct.pack_into("<3I", data, 0, *share)
        struct.pack_into("<3I", data, 64, *enter)
        return data

    def test_both_hooks_go_to_the_cave_and_come_back(self):
        kernel, data = FakeKernel(), self.image()
        jit_sharing.apply_words(data, kernel, kernel.CAVE)

        def words(va, n):
            return struct.unpack_from(f"<{n}I", data, kernel.offset(va, 4 * n))
        share, enter = words(jit_sharing.SHARE, 3), words(jit_sharing.ENTER, 3)
        self.assertEqual((share[0], share[2]), (jit_sharing.SHARE_WORDS[0], jit_sharing.NOP))
        self.assertEqual(enter[1:], jit_sharing.ENTER_WORDS[1:])
        for site, word, code, back in ((jit_sharing.SHARE + 4, share[1], jit_sharing.KEEP_JIT, jit_sharing.SHARE + 12),
                                       (jit_sharing.ENTER, enter[0], jit_sharing.PASS_JIT, jit_sharing.ENTER + 4)):
            cave = target(site, word)
            self.assertEqual(words(cave, len(code)), code)
            last = cave + 4 * len(code)
            self.assertEqual(target(last, words(last, 1)[0]), back)

    def test_cave_code_moves_the_right_bit(self):
        """按字段解码：只比常量的话，常量写错也照样通过。"""
        def ldst(word):         # (是否 ldr w, Rt, Rn, 偏移)
            self.assertEqual(word & 0xFF800000, 0xB9000000)
            return bool(word >> 22 & 1), word & 31, word >> 5 & 31, (word >> 10 & 0xFFF) * 4

        load, orr, store = jit_sharing.KEEP_JIT
        self.assertEqual((ldst(load), ldst(store)), ((True, 10, 25, 0x48), (False, 10, 25, 0x48)))
        self.assertEqual(orr & 0xFFC00000, 0x32000000)                          # orr w, w, #imm
        self.assertEqual((orr & 31, orr >> 5 & 31, orr >> 10 & 63), (10, 10, 0))     # 只有一位
        self.assertEqual(-(orr >> 16 & 63) % 32, 23)                            # used_for_jit

        load, extract, merge, displaced = jit_sharing.PASS_JIT
        self.assertEqual(ldst(load), (True, 9, 28, 0x48))
        self.assertEqual(extract & 0xFFC00000, 0x53000000)                      # ubfx w9, w9, #23, #1
        self.assertEqual((extract & 31, extract >> 5 & 31, extract >> 16 & 63, extract >> 10 & 63), (9, 9, 23, 23))
        self.assertEqual(merge & 0xFFE00000, 0x2A000000)                        # orr w5, w5, w9, lsl #4
        self.assertEqual((merge & 31, merge >> 5 & 31, merge >> 16 & 31, merge >> 10 & 63), (5, 5, 9, 4))
        self.assertEqual(displaced, jit_sharing.ENTER_WORDS[0])

    def test_needs_multiple_jit(self):
        """vm_map_entry_insert 只标第一个 JIT 区域，除非有 kc.multiple_jit。"""
        self.assertIn(multiple_jit.MultipleJit.id, jit_sharing.JitSharing.requires)
        sites = {va for va, _ in multiple_jit.SITES}
        ours = {base + 4 * i for base in (jit_sharing.SHARE, jit_sharing.ENTER) for i in range(3)}
        self.assertFalse(sites & ours)

    def test_unexpected_code_is_refused(self):
        kernel = FakeKernel()
        used = self.image()
        used[128] = 1
        for data in (self.image(share=(0, 0, 0)), self.image(enter=(0, 0, 0)), used):
            before = bytes(data)
            with self.assertRaises(ValueError):
                jit_sharing.apply_words(data, kernel, kernel.CAVE)
            self.assertEqual(data, before)


if __name__ == "__main__":
    unittest.main()
