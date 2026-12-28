"""J81 macOS 12：kc.spawn_disable_aslr 的原字节校验，以及新指令算出的 ip_flags。"""
import struct
import unittest

from patches.device.t7001.macos12.kc import spawn_disable_aslr as patch

M = 0xFFFFFFFF


class FakeKernel:
    def offset(self, va, size=1):
        if not patch.SITE <= va <= va + size <= patch.SITE + 64:
            raise ValueError(f"{va:#x}")
        return va - patch.SITE


def run(words, psa_flags, apptype, ip_flags):
    """只认这一段用到的指令，逐条解码执行；遇到别的指令就报错。"""
    mem = {(31, 0xC0): psa_flags, (31, 0xE4): apptype, (21, 0x48): ip_flags}
    r, eq, pc = [0xDEAD] * 32, None, 0
    while pc < len(words):
        w, step = words[pc], 1
        d, n, m = w & 31, w >> 5 & 31, w >> 16 & 31
        imm12, immr, imms = w >> 10 & 0xFFF, w >> 16 & 63, w >> 10 & 63
        top = w >> 22
        if top == 0x2E5:                                    # ldr w
            r[d] = mem[n, imm12 * 4]
        elif top == 0x2E4:                                  # str w
            mem[n, imm12 * 4] = r[d]
        elif top == 0x1E5:                                  # ldrh w
            r[d] = mem[n, imm12 * 2]
        elif top == 0x1E7:                                  # ldrsh w
            v = mem[n, imm12 * 2]
            r[d] = (v | 0xFFFF0000) if v & 0x8000 else v
        elif top == 0x14C and imms == immr:                 # ubfx #immr, #1
            r[d] = r[n] >> immr & 1
        elif top in (0x48, 0xC8):                           # and / orr 立即数（32 位元素）
            ones = (1 << imms + 1) - 1
            v = (ones >> immr | ones << (32 - immr)) & M
            r[d] = r[n] & v if top == 0x48 else r[n] | v
        elif w >> 21 == 0x150:                              # orr w, w, w, lsl
            r[d] = (r[n] | r[m] << imms) & M
        elif top == 0x1C4 and d == 31:                      # cmp #imm
            eq = r[n] == imm12
        elif w >> 21 == 0xD4 and w >> 10 & 63 == 0:         # csel eq
            r[d] = r[n] if eq else r[m]
        elif w >> 24 == 0x36:                               # tbz
            if not r[d] >> (w >> 19 & 31) & 1:
                step = w >> 5 & 0x3FFF
        elif w >> 24 == 0x54 and w & 15 == 1:               # b.ne
            if not eq:
                step = w >> 5 & 0x7FFFF
        else:
            raise AssertionError(f"没想到的指令 {w:#010x}")
        pc += step
    assert pc == len(words)
    return mem[21, 0x48]


class SpawnDisableAslr(unittest.TestCase):
    def test_flags(self):
        for flags in [1 << i for i in range(16)] + [0, 0x8100, 0x7EFF, 0xFFFF, 0x4082]:
            for apptype in (0, 0x700, 0x701, 0x1700, 0x300, 0xF00, 0x100, 0x87FF):
                for before in (0, 0x18, 0x20, 0xA38, 0x80000004):
                    old = run(patch.OLD, flags, apptype, before)
                    self.assertEqual(old, before | (0x200 if flags & 0x8000 else 0)
                                     | (0x800 if apptype & 0xF00 == 0x700 else 0))
                    self.assertEqual(run(patch.NEW, flags, apptype, before),
                                     old | (0x20 if flags & 0x100 else 0))

    def test_only_the_expected_code_is_replaced(self):
        data = bytearray(struct.pack("<16I", *patch.OLD, 1, 2, 3, 4))
        patch.apply_words(data, FakeKernel())
        self.assertEqual(struct.unpack("<16I", data), patch.NEW + (1, 2, 3, 4))
        before = bytes(data)
        with self.assertRaises(ValueError):
            patch.apply_words(data, FakeKernel())
        self.assertEqual(data, before)


if __name__ == "__main__":
    unittest.main()
