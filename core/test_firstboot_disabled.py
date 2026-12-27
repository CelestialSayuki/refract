"""单卷模式下 launchd disabled.plist 自动禁用 com.apple.metadata.mds，卷组模式保持不变。"""
import plistlib
import unittest

from core import target
from patches.system.macos12.impl.rootfs import firstboot


class FirstbootDisabledPlistTests(unittest.TestCase):
    def test_volume_group_keeps_only_sshd_enabled(self):
        for cfg in ({}, {"volumes": {}}, {"volumes": {"single_volume": False}}):
            parsed = plistlib.loads(firstboot.disabled_plist(cfg))
            self.assertEqual(parsed, {"com.openssh.sshd": False})

    def test_single_volume_disables_mds(self):
        parsed = plistlib.loads(firstboot.disabled_plist({"volumes": {"single_volume": True}}))
        self.assertEqual(parsed, {"com.openssh.sshd": False, "com.apple.metadata.mds": True})

    def test_real_targets(self):
        j81_t = target.load("j81-macos12")
        j81 = plistlib.loads(firstboot.disabled_plist(j81_t))
        self.assertNotIn("com.apple.metadata.mds", j81)
        self.assertIs(j81["com.openssh.sshd"], False)
        self.assertTrue(firstboot.should_mount_hardware(j81_t, 3))
        self.assertFalse(firstboot.should_mount_hardware(j81_t, None))

        self.assertFalse(firstboot.should_mount_hardware({"volumes": {"single_volume": True}}, 3))


if __name__ == "__main__":
    unittest.main()
