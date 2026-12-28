"""J72 与 J85 共用 A7 补丁时，机型相关的值各取各的。不需要设备和固件。"""
import struct
import unittest
from unittest import mock

from core import llb, target
from core.context import load_target
from patches.device.s5l8960x.ios15.rootfs import bluetooth as bluetoothd
from patches.device.s5l8960x.ios14.rootfs import motion as motion14
from patches.device.s5l8960x.ios15.rootfs import motion
from patches.device.s5l8960x.ios15.rootfs.camera_config import CameraConfig


class Ctx:
    def __init__(self, name):
        self.t = load_target(name)


class SharedA7Patches(unittest.TestCase):
    def setUp(self):
        self.j72, self.j85 = Ctx("j72-ios15"), Ctx("j85-ios15")

    def test_motion_uses_own_table_entry(self):
        for module, size in ((motion14, 1), (motion, 4)):
            a, b = module.cache_edits(self.j72), module.cache_edits(self.j85)
            self.assertEqual([y[0] - x[0] for x, y in zip(a, b) if x[0] != y[0]], [(0x2b - 0x26) * size] * 4)
            self.assertEqual([x[1:] for x in a], [y[1:] for y in b])

    def test_bluetooth_product_id(self):
        for ctx in (self.j72, self.j85):
            product = bytes.fromhex(ctx.t["device"]["product_id"])
            self.assertEqual(len(product), 20)
            head, tail = bluetoothd.edits(ctx)[:2]
            low, high = (word >> 5 & 0xffff for word in struct.unpack("<2I", tail[2]))
            self.assertEqual(head[2] + struct.pack("<HH", low, high), product)

    def test_model_paths(self):
        for ctx, model in ((self.j72, "J72"), (self.j85, "J85")):
            for item in CameraConfig().items_for(ctx):
                self.assertIn(f"/{model}/", item.dest)

    def test_no_baseband(self):
        self.assertIn("baseband", self.j72.t["features"])
        self.assertNotIn("baseband", self.j85.t["features"])

    def test_default_dfu_blocked_before_touching_device(self):
        rd = mock.Mock()
        with self.assertRaises(SystemExit):
            llb.Llb(self.j85, rd).dfu()
        self.assertEqual(rd.mock_calls, [])
        for name in target.devices():
            device = target.device(name)
            self.assertEqual(bool(device.get("llb_dfu_blocked")), device["soc"] == "s5l8960x", name)


if __name__ == "__main__":
    unittest.main()
