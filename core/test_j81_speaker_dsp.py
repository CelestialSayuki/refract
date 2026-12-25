"""J81 扬声器 DSP 调音的改写与"新内核配旧系统"的判断。不需要设备；输入是按原文件结构造的，不含 Apple 的文件。"""
import hashlib
import os
import plistlib
import struct
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("REFRACT_DEVICE", "j81")

from core.flow import ROOTFS_DONE
from patches.device.t7001.macos12.impl.rootfs import speaker_dsp as dsp
from patches.device.t7001.macos12.kc.audio_controls import SPEAKER_DSP, missing_tuning
from patches.device.t7001.macos12.rootfs.speaker_dsp import SpeakerDsp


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


GRAPH_TEXT = "box in in\n" + "".join(dsp.MONO_BOXES + dsp.MONO_WIRES) + "param mvol 0\n"
GRAPH_ITEM = {"Path": "Generic/DSP/Graphs/builtin_speaker_out.dspg", "Type": "DSPGraph", "Substitutions": {"fs": "48000", "numChansOut": "2"}}
RAW_ITEM = {**GRAPH_ITEM, "Path": "Generic/DSP/Graphs/builtin_speaker_out_raw.dspg"}
STRIP_ITEM = {"Path": "Generic/DSP/Strips/builtin_speaker_out_2ch.austrip", "Type": "AUStrip"}
PROPERTY_ITEM = {"Path": "Generic/DSP/Strips/builtin_speaker_out.propstrip", "Type": "PropertyStrip"}


def output(*items):
    return [{"Hardware": [dict(i) for i in items]}]


def full_database():
    speaker = {f"48k - General - {n}Ch": {**entry(0, n), "Output": output(GRAPH_ITEM, STRIP_ITEM)} for n in (1, 2, 4, 6)}
    speaker["48k - Movie"] = {**entry(3), "Output": output(GRAPH_ITEM, STRIP_ITEM)}
    speaker["48k - Diagnostic"] = {**entry(9), "Output": output(RAW_ITEM)}
    return {"Generic": {"Built-in Speaker": speaker, "Built-in Headphone": {"48k": {"Output": output(RAW_ITEM)}}}}


class ProtectionTests(unittest.TestCase):
    def test_every_mode_is_protected(self):
        out = plistlib.loads(dsp.database(plistlib.dumps(full_database()), True))["Generic"]
        self.assertEqual(sorted(out["Built-in Speaker"]), ["48k - Diagnostic", "48k - General - 2Ch", "48k - Movie"])
        for mode in out["Built-in Speaker"].values():
            self.assertEqual(mode["Output"], output(GRAPH_ITEM, STRIP_ITEM, PROPERTY_ITEM))
        self.assertEqual(out["Built-in Headphone"], full_database()["Generic"]["Built-in Headphone"])

    def test_unknown_graph_is_an_error(self):
        for item in ({**GRAPH_ITEM, "Path": "Generic/DSP/Graphs/other.dspg"},
                     {**GRAPH_ITEM, "Substitutions": {"fs": "48000", "numChansOut": "4"}}):
            data = full_database()
            data["Generic"]["Built-in Speaker"]["48k - Movie"]["Output"] = output(item, STRIP_ITEM)
            with self.assertRaises(ValueError):
                dsp.database(plistlib.dumps(data), True)

    def test_graph_has_one_way_out_and_it_is_protected(self):
        out = dsp.graph(GRAPH_TEXT.encode(), True).decode()
        self.assertEqual(out, "box in in\n" + dsp.PROTECTION_LINES + "param mvol 0\n" + dsp.PROTECTION_PARAMETERS)
        wires = [line.split()[1:3] for line in out.splitlines() if line.startswith("wire ")]
        self.assertEqual(wires, [["NBandEQ", "PreSpp3Reblocker"], ["PreSpp3Reblocker", "(SpeakerProtect"],
                                 ["PreSpp3Reblocker", "SilentTelemetry"], ["SilentTelemetry", "(SpeakerProtect"],
                                 ["SpeakerProtect", "PostSpp3Reblocker"], ["PostSpp3Reblocker", "out"]])
        self.assertIn("param mtel 1\nwireGraphParam mtel (SilentTelemetry 1)\n", out)      # 参数 1 是静音

    def test_properties_select_open_loop_and_j81_file(self):
        box, = plistlib.loads(dsp.properties())["Boxes"]
        self.assertEqual(box, {"Name": "SpeakerProtect", "Properties": [
            {"Number": 64004, "UInt32": 0},
            {"Number": 64003, "Path": "/System/Library/Audio/Tunings/Generic/DSP/Strips/j81-aufx-spp3-appl.plist"}]})

    def test_parameters_must_be_the_checked_file(self):
        with self.assertRaises(ValueError):
            dsp.parameters(b"other")
        with mock.patch.object(dsp, "PARAMS_SHA256", hashlib.sha256(b"known").hexdigest()):
            self.assertEqual(dsp.parameters(b"known"), b"known")

    def test_build_follows_the_switch(self):
        with tempfile.TemporaryDirectory() as work:
            work = Path(work)
            sources = {dsp.DATABASE: plistlib.dumps(full_database()), dsp.GRAPH: GRAPH_TEXT.encode(), dsp.STRIP: preset(),
                       dsp.CONFIG: plistlib.dumps({"DSP Devices": {"Built-in Speaker": {"Parameters": {"OutputVolumeInitial": 0}}}})}
            for rel, data in sources.items():
                (work / "mac" / rel).parent.mkdir(parents=True, exist_ok=True)
                (work / "mac" / rel).write_bytes(data)
            params = work / "ipad" / dsp.IPAD_PARAMS
            params.parent.mkdir(parents=True)
            params.write_bytes(b"known")
            ctx = SimpleNamespace(t={"gpu_source": "j81"}, wk=lambda *p: str(work.joinpath("wk", *p)),
                                  mount_userland=lambda: str(work / "mac"), mount_rootfs=lambda kind: str(work / "ipad"))
            built = lambda: {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}
            with self.assertRaises(ValueError):                     # 参数核对不上：停下，不退回没有保护的调音
                dsp.build(ctx)
            with mock.patch.object(dsp, "PARAMS_SHA256", hashlib.sha256(b"known").hexdigest()):
                root = dsp.build(ctx)
            self.assertEqual(set(built()), {*dsp.FILES, *dsp.PROTECTION_FILES})
            self.assertEqual(built()[dsp.PARAMS], b"known")
            ctx.t["speaker_protection"] = False
            root = dsp.build(ctx)
            self.assertEqual(built(), {rel: change(sources[rel]) for rel, change in dsp.FILES.items()})

    def test_switching_off_removes_added_files(self):
        self.assertEqual(SpeakerDsp.settings, {dsp.SETTING: True})
        for on in (True, False):
            commands = []
            ssh = SimpleNamespace(deploy_path=lambda *a, **k: None, sh=commands.append, sync=lambda: None)
            ctx = SimpleNamespace(t={dsp.SETTING: on}, ssh=ssh, installation=SimpleNamespace(mount_system=lambda: None))
            with mock.patch.object(dsp, "build", return_value="root"):
                SpeakerDsp().apply(ctx)
            self.assertEqual(commands, [] if on else ["/bin/rm -f " + " ".join(f"/mnt6/{p}" for p in dsp.PROTECTION_FILES)])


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
