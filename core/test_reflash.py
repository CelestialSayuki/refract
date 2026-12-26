"""刷过机的判定（core/slots_cli.bind_identity）：容器 UUID 变了，或老记录里装过的系统分区全没了。"""
import json
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

from core import slots, slots_cli, target


ECID = "000000f5cdcbab24"


class ReflashTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = tmp.name
        self.dir = os.path.join(self.base, ECID, "token")
        os.makedirs(self.dir)
        with open(os.path.join(self.base, target.GENERATION_FILE), "w") as f:
            json.dump({"current": [ECID, "token"]}, f)
        self.work = os.path.join(self.base, "work")
        for patch in (mock.patch.object(target, "state_dir", lambda *_: self.base),
                      mock.patch.object(slots_cli, "workdir_of", lambda sid: os.path.join(self.work, sid)),
                      mock.patch.dict(os.environ)):
            patch.start()
            self.addCleanup(patch.stop)
        os.environ.pop("REFRACT_SLOTS_STATE", None)

    def bind(self, container, slices, recorded=None, checkpoints=True):
        version = next(iter(slots.VERSION_TARGETS))     # 当前设备能装的任一版本
        state, sid = slots.new_system(slots.default_state(), version, 6, 7, slots.default_config(version))
        slots.save_state(slots_cli.state_path(), {**state, "device_id": ECID, **({"container": recorded} if recorded else {})})
        if checkpoints:
            os.makedirs(os.path.join(self.work, sid, ".checkpoints"), exist_ok=True)
        rd = SimpleNamespace(device_ecid=ECID, container_uuid=lambda: container,
                             sh=lambda _: " ".join(f"disk0s1s{n}" for n in slices).encode())
        try:
            slots_cli.bind_identity(rd)
            flashed = False
        except slots_cli.Reflashed:
            flashed = True
        new = slots_cli._state()
        self.assertEqual(new.get("container"), container or recorded)
        self.assertEqual(new["systems"] == {}, flashed)
        return flashed

    def test_uuid(self):
        self.assertFalse(self.bind("a", (1, 2), recorded="a"))      # 只是删了卷
        self.assertFalse(self.bind(None, (1, 2), recorded="a"))     # 读不到不下结论
        self.assertTrue(self.bind("b", (1, 2), recorded="a"))

    def test_record_without_uuid(self):
        self.assertFalse(self.bind("a", (1, 2), checkpoints=False))  # 还没装过
        self.assertFalse(self.bind("a", (1, 2, 6, 7)))
        self.assertTrue(self.bind("a", (1, 2)))


if __name__ == "__main__":
    unittest.main()
