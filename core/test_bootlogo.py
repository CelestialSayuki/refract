"""iBootIm 编解码往返，成品图尺寸与面板一致。"""
import importlib.util
import os
import random
import unittest
from unittest import mock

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

    @unittest.skipUnless(importlib.util.find_spec("PIL"), "没装 Pillow")
    def test_art_matches_panels(self):
        from PIL import Image
        for theme in ("light", "dark"):
            with mock.patch.dict(os.environ, REFRACT_THEME=theme):
                for device, (width, height) in bootlogo.PANELS.items():
                    with Image.open(bootlogo.art_path(device)) as image:
                        self.assertEqual(image.size, (width, height))
                    if device.startswith("j"):
                        with Image.open(bootlogo.art_path(device, rotated=True)) as image:
                            self.assertEqual(image.size, (height, width))


if __name__ == "__main__":
    unittest.main()
