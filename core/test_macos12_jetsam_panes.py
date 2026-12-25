"""J81 macOS 12：jetsam 表里界面服务的上限和档位。"""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from patches.device.t7001.macos12.impl.rootfs import jetsam
from patches.device.t7001.macos12.rootfs.jetsam import Jetsam


class JetsamPanes(unittest.TestCase):
    PANE = "com.apple.preference.desktopscreeneffect.desktop.remoteservice"

    def table(self):
        def limit(mb):
            return dict(ActiveSoftMemoryLimit=mb, InactiveSoftMemoryLimit=mb)
        return {"Version4": {"XPCService": {"Override": {
            "Global": {"JetsamPriority": 0}, self.PANE: limit(15), "com.apple.LookupViewService": limit(15),
            "com.apple.geod": limit(15), "com.example.BigViewService": limit(1000)}}}}

    def test_visible_services_get_the_app_treatment(self):
        out = jetsam.compose(self.table())[0]
        services = out["Version4"]["XPCService"]["Override"]
        for label in (self.PANE, "com.apple.LookupViewService"):
            self.assertEqual(services[label], dict(ActiveSoftMemoryLimit=300, InactiveSoftMemoryLimit=300, JetsamPriority=1))
        self.assertEqual(services["com.example.BigViewService"]["ActiveSoftMemoryLimit"], 1000)      # 只抬不降
        self.assertEqual(services["com.apple.geod"], self.table()["Version4"]["XPCService"]["Override"]["com.apple.geod"])
        self.assertEqual(jetsam.compose(out)[0], out)

    def test_checkpoint_follows_the_table(self):
        before = Jetsam().checkpoint_version
        with tempfile.TemporaryDirectory() as tmp:
            changed = Path(tmp) / "jetsam.py"
            changed.write_bytes(Path(jetsam.__file__).read_bytes() + b"\n# x\n")
            with mock.patch.object(jetsam, "__file__", str(changed)):
                self.assertNotEqual(Jetsam().checkpoint_version, before)
        self.assertEqual(Jetsam().checkpoint_version, before)


if __name__ == "__main__":
    unittest.main()
