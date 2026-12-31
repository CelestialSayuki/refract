import unittest

from patches.device.s5l8960x.macos11.kc.audio_names import CHIPS, RET, SPEAKERS, name_getter, rename_chip
from patches.lib.epitaxy.isa import adrp

VM, NAME = 0xfffffff005f6c000, 0xfffffff004d9681a
NOP = 0xd503201f


class AudioNames(unittest.TestCase):
    def test_rename_keeps_layout_and_refuses_ambiguity(self):
        data = bytearray(b"x" + CHIPS + b"dopo\0")
        rename_chip(data, 0, len(data))
        self.assertEqual(len(data), 1 + len(CHIPS) + 5)
        self.assertIn(b"\0" + SPEAKERS, data)
        self.assertTrue(data.endswith(b"\0dopo\0"))
        for bad in (b"CS35L19\0", CHIPS + CHIPS):
            with self.assertRaises(ValueError):
                rename_chip(bytearray(bad), 0, len(bad))

    def test_getter_must_be_unique(self):
        def getter(i):
            return [adrp(VM + 4 * i, NAME, 0), 0x91000000 | (NAME & 0xfff) << 10, RET]
        self.assertEqual(name_getter([NOP] * 3 + getter(3) + [NOP], VM, NAME), 3)
        for bad in ([NOP] * 6, getter(0) + getter(3)):
            with self.assertRaises(ValueError):
                name_getter(bad, VM, NAME)


if __name__ == "__main__":
    unittest.main()
