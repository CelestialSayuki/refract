"""J81 扬声器 DSP 调音的改写与"新内核配旧系统"的判断。不需要设备；输入是按原文件结构造的，不含 Apple 的文件。"""
import os
import plistlib
import struct
import tempfile
import unittest
from types import SimpleNamespace

os.environ.setdefault("REFRACT_DEVICE", "j81")

from core.flow import ROOTFS_DONE
from patches.device.t7001.macos12.impl.rootfs import speaker_dsp as dsp
from patches.device.t7001.macos12.kc.audio_controls import SPEAKER_DSP, missing_tuning


def entry(kind, channels=None):
    properties = [{"Selector": "cdes", "Value": {"kind": kind}}]
    if channels:
        properties.append({"Selector": "hwch", "Value": channels})
    return {"DSPDeviceProperties": properties, "Output": []}


def preset(gain=-12.0, freq=120.0):
    values = [(0, gain), (2000, 2.0), (3000, freq), (3001, 57.8)]
    blob = struct.pack(">III", 0, 0, len(values)) + b"".join(struct.pack(">If", *v) for v in values)
    return plistlib.dumps({"strips": [{"effects": [{"displayname": "Gain", "aupreset": {}},
                                                   {"displayname": "NBandEQ", "aupreset": {"data": blob}}]}]})


def values(data):
    blob = plistlib.loads(data)["strips"][0]["effects"][1]["aupreset"]["data"]
    return dict(struct.unpack_from(">If", blob, 12 + 8 * i) for i in range(struct.unpack_from(">I", blob, 8)[0]))


class TuningTests(unittest.TestCase):
    def test_database_keeps_stereo_without_channel_condition(self):
        speaker = {"48k - Movie": entry(3), **{f"48k - General - {n}Ch": entry(0, n) for n in (1, 2, 4, 6)}}
        source = {"Generic": {"Built-in Speaker": speaker, "Built-in Headphone": {"x": 1}}}
        out = plistlib.loads(dsp.database(plistlib.dumps(source)))["Generic"]
        self.assertEqual(sorted(out["Built-in Speaker"]), ["48k - General - 2Ch", "48k - Movie"])
        self.assertEqual(out["Built-in Speaker"]["48k - General - 2Ch"], entry(0))
        self.assertEqual(out["Built-in Headphone"], {"x": 1})

    def test_graph_becomes_stereo(self):
        text = "box in in\n" + "".join(dsp.MONO_BOXES + dsp.MONO_WIRES) + "param mvol 0\n"
        out = dsp.graph(text.encode()).decode()
        self.assertEqual(out, "box in in\n" + dsp.STEREO_WIRE + "param mvol 0\n")
        with self.assertRaises(ValueError):
            dsp.graph(out.encode())

    def test_equalizer_changes_two_values_only(self):
        out = values(dsp.strip(preset()))
        self.assertEqual((out[0], out[3000], out[2000]), (-3.0, 200.0, 2.0))
        self.assertAlmostEqual(out[3001], 57.8, places=4)
        with self.assertRaises(ValueError):
            dsp.strip(preset(gain=0.0))

    def test_initial_volume(self):
        source = {"DSP Devices": {"Built-in Speaker": {"Parameters": {"OutputVolumeInitial": 0, "OutputVolumeMin": -63.5}}}}
        parameters = plistlib.loads(dsp.config(plistlib.dumps(source)))["DSP Devices"]["Built-in Speaker"]["Parameters"]
        self.assertEqual(parameters, {"OutputVolumeInitial": -20.0, "OutputVolumeMin": -63.5})


class KernelWithoutTuningTests(unittest.TestCase):
    def test_only_installed_system_without_marker(self):
        with tempfile.TemporaryDirectory() as work:
            ctx = SimpleNamespace(slot=None, wk=lambda *p: os.path.join(work, *p))
            self.assertFalse(missing_tuning(ctx))
            ctx.slot = {"installed": False}
            self.assertFalse(missing_tuning(ctx))
            ctx.slot = {"installed": True}
            self.assertFalse(missing_tuning(ctx))                    # 正在重装：断点刚清空
            os.makedirs(os.path.join(work, ".checkpoints"))
            for name, expected in ((ROOTFS_DONE, True), (SPEAKER_DSP, False)):
                open(os.path.join(work, ".checkpoints", name), "w").close()
                self.assertEqual(missing_tuning(ctx), expected)


if __name__ == "__main__":
    unittest.main()
