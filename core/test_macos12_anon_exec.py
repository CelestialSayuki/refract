"""J81 macOS 12：kc.anon_exec 的原字节校验和代码洞里的指令。"""
import struct
import unittest

from patches.device.t7001.macos12.kc import anon_exec


class FakeKernel:
    CAVE = 0xfffffff005a41fa0
    BASES = (anon_exec.FIRST, CAVE)

    def offset(self, va, size=1):
        for i, base in enumerate(self.BASES):
            if base <= va and va + size <= base + 64:
                return 64 * i + va - base
        raise ValueError(f"{va:#x}")


def branch(pc, word):
    assert word >> 26 == 5, f"{word:#x} 不是 b"
    return pc + 4 * ((word & 0x3FFFFFF) - ((word & 0x2000000) << 1))


class AnonExec(unittest.TestCase):
    def image(self, words=anon_exec.WORDS):
        data = bytearray(128)
        struct.pack_into(f"<{len(words)}I", data, 0, *words)
        return data

    def test_hook_goes_to_the_cave_and_comes_back(self):
        kernel, data = FakeKernel(), self.image()
        anon_exec.apply_words(data, kernel, kernel.CAVE)
        words = struct.unpack_from("<6I", data)
        self.assertEqual(words[:4] + words[5:], anon_exec.WORDS[:4] + anon_exec.WORDS[5:])
        self.assertEqual(branch(anon_exec.SITE, words[4]), kernel.CAVE)
        cave = struct.unpack_from(f"<{len(anon_exec.CODE) + 1}I", data, 64)
        self.assertEqual(cave[:-1], anon_exec.CODE)
        self.assertEqual(cave[0], anon_exec.WORDS[4])           # 原来的 tst 还在
        self.assertEqual(branch(kernel.CAVE + 4 * len(anon_exec.CODE), cave[-1]), anon_exec.SITE + 4)

    def test_fields(self):
        """按字段解码：两条跳转都到最后的 b；测的是 VM_PROT_EXECUTE 和 internal。"""
        _, bne, tbz, obj, load, tst = anon_exec.CODE
        end = len(anon_exec.CODE)
        self.assertEqual((bne >> 24, bne & 15, 1 + (bne >> 5 & 0x7FFFF)), (0x54, 1, end))
        self.assertEqual((tbz >> 24, tbz & 31, tbz >> 19 & 31, 2 + (tbz >> 5 & 0x3FFF)), (0x36, 9, 9, end))
        self.assertEqual((obj >> 22, obj >> 10 & 0xFFF, obj >> 5 & 31, obj & 31), (0x3E5, 0, 13, 12))
        self.assertEqual((load >> 22, (load >> 10 & 0xFFF) * 4, load >> 5 & 31, load & 31), (0x2E5, 0x74, 12, 12))
        self.assertEqual((tst >> 23, tst & 31, tst >> 5 & 31, tst >> 10 & 63), (0xE4, 31, 12, 0))
        self.assertEqual(-(tst >> 16 & 63) % 32, 16)

    def test_unexpected_code_is_refused(self):
        kernel = FakeKernel()
        used = self.image()
        used[64] = 1
        for data in (self.image((0,) * 6), used):
            before = bytes(data)
            with self.assertRaises(ValueError):
                anon_exec.apply_words(data, kernel, kernel.CAVE)
            self.assertEqual(data, before)


if __name__ == "__main__":
    unittest.main()
