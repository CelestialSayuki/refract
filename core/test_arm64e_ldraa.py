"""ldraa/ldrab 的写回形式：±256 内改成前变址 ldr，其余原样留下。"""
import unittest

import numpy as np

from patches.lib.userland import arm64e


def ldra(simm, wb, rn, rt, key=0):
    s = (simm >> 3) & 0x3FF
    return 0xF8200400 | key << 23 | (s >> 9) << 22 | (s & 0x1FF) << 12 | wb << 11 | rn << 5 | rt


def one(word):
    w = np.array([word], dtype="<u4")
    return arm64e.rewrite(w), int(w[0])


class LdraaWriteback(unittest.TestCase):
    def test_libcxxabi_dynamic_cast(self):
        # __dynamic_cast：ldraa x9, [x8, #48]! → ldr x9, [x8, #48]!
        self.assertEqual(ldra(48, 1, 8, 9), 0xF8206D09)
        stats, w = one(0xF8206D09)
        self.assertEqual(w, 0xF8430D09)
        self.assertEqual(stats, {"ldraa": 1})

    def test_range(self):
        for key in (0, 1):
            for simm in range(-4096, 4096, 8):
                stats, w = one(ldra(simm, 1, 5, 6, key))
                if -256 <= simm < 256:
                    self.assertEqual(w, 0xF8400C00 | (simm & 0x1FF) << 12 | 5 << 5 | 6)
                else:
                    self.assertEqual(w, ldra(simm, 1, 5, 6, key))
                    self.assertEqual(stats, {"left.ldraa": 1})


if __name__ == "__main__":
    unittest.main()
