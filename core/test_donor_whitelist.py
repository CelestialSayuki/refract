"""覆盖 s1 前的快照必须包含流水线要从原机系统读的每个文件（否则覆盖后再也读不到）。不需要设备。"""
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from core import donors
from core import patch as pm
from core import target
from core.context import load_target


class DonorWhitelistTests(unittest.TestCase):
    def test_every_device_read_is_whitelisted(self):
        for device in target.devices():
            entries = donors.whitelist(device)
            for name in target.versions(device).values():
                loaded = load_target(name)
                ctx = SimpleNamespace(im4m=lambda: __file__, t=loaded, native="native", mount_rootfs=lambda profile: "/nonexistent", mount_userland=lambda: "/nonexistent")
                sel = pm.select(loaded)
                with mock.patch.object(Path, "iterdir", return_value=()):             # 不挂系统镜像
                    sources = {item.source.split(":", 1)[1]
                               for patch in sel["rootfs"] + sel.get("kc", [])
                               for item in (patch.items_for(ctx) if hasattr(patch, "items_for") else getattr(patch, "items", ()))
                               if item.source.startswith("device_s1:")}
                with self.subTest(target=name):
                    self.assertEqual(sorted(p for p in sources if not any(p == e or p.startswith(e + "/") for e in entries)), [],
                                     "以下原机文件不在 donor 白名单中")


if __name__ == "__main__":
    unittest.main()
