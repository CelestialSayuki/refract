"""A7 各机型（J71、J72、J85）共用同一套补丁时，机型相关的值各取各的。不需要设备和固件。"""
import struct
import unittest
from unittest import mock

from core import llb, target
from core.context import load_target
from patches.device.s5l8960x.rootfs.camera import Camera
from patches.device.s5l8960x.rootfs.motion import platform_edits
from patches.lib.userland import bluetoothd

MODELS = {"j71": 0x25, "j72": 0x26, "j85": 0x2b}        # CoreLocation 的硬件枚举


class Ctx:
    def __init__(self, name):
        self.t = load_target(name)


class SharedA7Patches(unittest.TestCase):
    def test_motion_uses_own_table_entry(self):
        for version, size in (("ios14", 1), ("ios15", 4)):
            base = platform_edits(Ctx(f"j72-{version}"), "CoreLocation", "CoreMotion")
            for model, index in MODELS.items():
                edits = platform_edits(Ctx(f"{model}-{version}"), "CoreLocation", "CoreMotion")
                self.assertEqual({y[0] - x[0] for x, y in zip(base, edits)}, {0, (index - MODELS["j72"]) * size})
                self.assertEqual([x[1:] for x in base], [y[1:] for y in edits])

    def test_bluetooth_product_id(self):
        for model in MODELS:
            product = target.device(model)["product_id"]
            head, tail = bluetoothd.identity_edits((0, 0), bluetoothd.CHIPSET, product)
            low, high = (word >> 5 & 0xffff for word in struct.unpack("<2I", tail[2]))
            self.assertEqual((head[2] + struct.pack("<HH", low, high)).hex(), product)

    def test_model_paths(self):
        for model in MODELS:
            for item in Camera().items_for(Ctx(f"{model}-ios15")):
                self.assertIn(f"/{model.upper()}/", item.dest)

    def test_only_cellular_has_baseband(self):
        self.assertEqual([model for model in MODELS if "baseband" in Ctx(f"{model}-ios15").t["features"]], ["j72"])

    def test_default_dfu_blocked_before_touching_device(self):
        for model in MODELS:
            rd = mock.Mock()
            with self.assertRaises(SystemExit):
                llb.Llb(Ctx(f"{model}-ios15"), rd).dfu()
            self.assertEqual(rd.mock_calls, [])
        for name in target.devices():
            device = target.device(name)
            self.assertEqual(bool(device.get("llb_dfu_blocked")), device["soc"] == "s5l8960x", name)


if __name__ == "__main__":
    unittest.main()
