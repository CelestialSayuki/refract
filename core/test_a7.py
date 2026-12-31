"""A7 各机型（J71、J72、J85、J86）共用同一套补丁时，机型相关的值各取各的。不需要设备和固件。"""
import struct
import unittest
from unittest import mock

from core import llb, patch, target
from core.context import load_target
from patches.device.s5l8960x.ios14.rootfs import agx as agx14
from patches.device.s5l8960x.ios14.rootfs import motion as motion14
from patches.device.s5l8960x.ios15.rootfs import agx as agx15
from patches.device.s5l8960x.ios15.rootfs import motion as motion15
from patches.device.s5l8960x.ios15.rootfs.camera import Camera
from patches.device.s5l8960x.ios15.rootfs import speaker as speaker15
from patches.device.s5l8960x.ios15.rootfs.photos import Photos
from patches.device.s5l8960x.ios16.rootfs import agx as agx16
from patches.device.s5l8960x.ios16.rootfs import speaker as speaker16
from patches.device.s5l8960x.rootfs import speaker
from patches.lib.userland import bluetoothd, macho_patch

MODELS = {"j71": 0x25, "j72": 0x26, "j85": 0x2b, "j86": 0x2d}        # CoreLocation 的硬件枚举


class Ctx:
    def __init__(self, name):
        self.t = load_target(name)


class SharedA7Patches(unittest.TestCase):
    def test_motion_uses_own_table_entry(self):
        for version, step, size in (("ios14", motion14.Motion(), 1), ("ios15", motion15.Motion(), 4)):
            base = step.cache_edits(Ctx(f"j72-{version}"), None)
            for model, index in MODELS.items():
                edits = step.cache_edits(Ctx(f"{model}-{version}"), None)
                self.assertEqual({y[0] - x[0] for x, y in zip(base, edits)}, {0, (index - MODELS["j72"]) * size})
                self.assertEqual([x[1:] for x in base], [y[1:] for y in edits])

    def test_display_asked_before_half_turn(self):
        for module, flag in ((agx14, 2), (agx15, 2), (agx16, 3)):
            with self.subTest(module=module.__name__):
                address, before, after = module.ASK_BEFORE_HALF_TURN
                self.assertIn(module.ASK_BEFORE_HALF_TURN, module.Agx.release.cache_edits)
                self.assertEqual(len(before), len(after))
                self.assertEqual(before[8:8 + flag * 4], after[8:8 + flag * 4])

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
        self.assertEqual([model for model in MODELS if "baseband" in Ctx(f"{model}-ios15").t["features"]], ["j72", "j86"])

    def test_photos_skips_astc_thumbnails(self):
        ((address, before, after),) = Photos().cache_edits(None, None)
        self.assertEqual(address % 4, 0)
        self.assertEqual(struct.unpack("<2I", before + after), (0x38686800, 0x52800020))        # ldrb w0, [x0, x8] / mov w0, #1
        for model in target.devices():                                                         # 只给没有 ASTC 的 A7
            try:
                chosen = patch.select(load_target(f"{model}-ios15"))["rootfs"]
            except (SystemExit, KeyError):
                continue
            self.assertEqual("rootfs.photos" in [step.id for step in chosen], target.device(model)["soc"] == "s5l8960x", model)

    def test_speaker_only_for_models_without_settings(self):
        """J71、J72 在 15、16 的 VirtualAudio 里有设置，不能改；J85 的每处改动不重叠，原长度不变。"""
        for step, product in ((speaker15.Speaker(), 42), (speaker16.Speaker(), 50)):
            system = step.release.system
            with self.subTest(system=system):
                self.assertEqual([model for model in MODELS if step.items_for(Ctx(f"{model}-{system}"))], ["j85"])
                sites = sorted((offset, macho_patch._bytes(before), macho_patch._bytes(after))
                               for offset, before, after in speaker.edits(step.release, product))
                for (offset, before, after), following in zip(sites, [*sites[1:], (1 << 32,)]):
                    self.assertEqual(len(before), len(after))
                    self.assertNotEqual(before, after)
                    self.assertLessEqual(offset + len(before), following[0])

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
