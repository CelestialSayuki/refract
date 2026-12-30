"""每套系统独立的钥匙包密钥：标签替换、迁移顺序与失败时不改文件。"""
import contextlib
import plistlib
import struct
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from core import log
from patches.lib.keys import bagkey

IV = bytes(range(16))


def bag(name="BAG1", fmt=plistlib.FMT_BINARY):
    return plistlib.dumps({"_MKBWIPEID": bagkey.number(name), "_MKBIV": IV, "_MKBPAYLOAD": bytes(range(256)) * 8}, fmt=fmt)


class Device:
    """假设备：一个文件加一组密钥。"""
    def __init__(self, raw, keys, full=False):
        self.raw, self.keys, self.full, self.log = raw, dict(keys), full, []

    def pull_file(self, _, dest):
        Path(dest).write_bytes(self.raw)
        return dest

    def write_range(self, _, at, value):
        self.log.append("file")
        self.raw = self.raw[:at] + value + self.raw[at + len(value):]

    def sync(self):
        pass

    @contextlib.contextmanager
    def locker(self, *_):
        def run(op, *names):
            if op == "iv":
                key = self.keys.get(names[0])
                return (0, "iv " + key.hex()) if key else (4, "absent")
            if self.full:
                return 6, "store failed"
            self.log.append("key")
            self.keys[names[1]] = self.keys[names[0]]
            return 0, "ok stored"
        yield run


class BagKeyTest(unittest.TestCase):
    def adopt(self, device):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(bagkey, "_locker", device.locker), \
                mock.patch.object(bagkey, "_record"):
            result = bagkey.adopt(SimpleNamespace(wk=lambda _: f"{tmp}/kb", data_mount="/mnt7"), device, 4)
            self.assertFalse(Path(tmp, "kb").exists())
            return result

    def test_adopt_stores_key_before_touching_file(self):
        for fmt in (plistlib.FMT_BINARY, plistlib.FMT_XML):
            device = Device(bag(fmt=fmt), {"BAG1": IV})
            self.assertEqual(self.adopt(device), "RS04")
            self.assertEqual(device.log, ["key", "file"])
            self.assertEqual(device.raw, bag("RS04", fmt))
            self.assertEqual(device.keys["BAG1"], IV)

    def test_adopt_twice_changes_nothing(self):
        device = Device(bag("RS04"), {"RS04": IV})
        self.adopt(device)
        self.assertEqual(device.log, [])

    def test_failures_leave_file_alone(self):
        for keys, full in (({"BAG1": IV}, True), ({"BAG1": bytes(16)}, False), ({}, False)):
            device = Device(bag(), keys, full)
            with self.assertRaises(log.Die):
                self.adopt(device)
            self.assertEqual(device.raw, bag())

    def test_sweep_frees_only_keys_no_system_uses(self):
        from core import slots, slots_cli
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(slots_cli, "state_path", lambda: f"{tmp}/s.json"):
            freed = []
            state = slots.default_state()
            state["systems"]["15-1"] = {"data": 7}
            state["systems"]["13-1"] = {"data": 4}
            state["bag_keys"] = ["RS04", "RS05", "RS07"]
            slots.save_state(f"{tmp}/s.json", state)
            bagkey._sweep(lambda op, name: (freed.append(name), (0, "ok"))[1])
            self.assertEqual(freed, ["RS05"])                       # 换过分区留下的
            bagkey._sweep(lambda op, name: (freed.append(name), (0, "ok"))[1], leaving="13-1")
            self.assertEqual(freed, ["RS05", "RS04"])               # 正在删的系统
            self.assertEqual(slots.load_state(f"{tmp}/s.json")["bag_keys"], ["RS07"])

    def test_patch_keybagd(self):
        old, new = bagkey.number("BAG1"), bagkey.number("RS04")
        code = lambda n: struct.pack("<III", 0x52800000 | (n & 0xffff) << 5 | 2, 0xd503201f, 0x72a00000 | (n >> 16) << 5 | 2)
        tail = struct.pack("<4I", *[0xd503201f] * 4)
        self.assertEqual(bagkey.patch_keybagd(code(old) + tail, "RS04", 1), code(new) + tail)
        with self.assertRaises(ValueError):
            bagkey.patch_keybagd(code(old) + tail, "RS04", 3)


if __name__ == "__main__":
    unittest.main()
