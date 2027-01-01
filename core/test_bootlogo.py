"""iBootIm 编解码往返。"""
import random
import unittest

from core import bootlogo


class BootLogoTests(unittest.TestCase):
    def test_roundtrip(self):
        rng = random.Random(1)
        width, height = 97, 61
        noise = bytes(rng.randrange(256) for _ in range(width * 4 * 20))
        pixels = (noise + b"\0" * 9000 + b"\x10\x20\x30\0" * 2000 + noise).ljust(width * height * 4, b"\x07")
        pixels = pixels[:width * height * 4]
        blob = bootlogo.encode(width, height, pixels, x=-1, y=-134)
        self.assertEqual(bootlogo.decode(blob), (width, height, b"argb", -1, -134, pixels))


if __name__ == "__main__":
    unittest.main()
