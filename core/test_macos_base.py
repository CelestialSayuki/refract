"""rootfs.macos_base：装好的系统上只重跑 rootfs 要在动手之前停下，记录、断点和系统卷都不动。"""
import os
import unittest
from types import SimpleNamespace

os.environ.setdefault("REFRACT_DEVICE", "j81")    # core 模块导入时就绑定设备

from core import log
from patches.system.macos12.rootfs.macos_base import MacosBase


class FakeSession:
    def __init__(self, installed):
        self.installed, self.calls = installed, []

    def check_mountpoint(self, device, mountpoint):
        self.calls.append(("check", device))

    def mount(self, slice_no, mountpoint, ro=False):
        self.calls.append(("mount", slice_no, mountpoint, ro))

    def sh(self, cmd, **_):
        self.calls.append(("sh", cmd))
        return b"yes\n" if self.installed and "test -e" in cmd else b""


def context(installed):
    return SimpleNamespace(ssh=FakeSession(installed), t={"mounts": {"system_b": 1}})


class RefuseInstalledTests(unittest.TestCase):
    def test_installed_system_stops_before_any_write(self):
        ctx = context(True)
        with self.assertRaises(log.Die) as raised:
            MacosBase()._refuse_installed(ctx)
        self.assertIn("patch-rootfs", raised.exception.message)
        self.assertTrue(all(call[3] for call in ctx.ssh.calls if call[0] == "mount"))      # 只读
        self.assertEqual(ctx.ssh.calls[-1], ("sh", "/sbin/umount /mnt6"))                   # 停之前已卸载

    def test_fresh_or_interrupted_install_goes_on(self):
        ctx = context(False)
        MacosBase()._refuse_installed(ctx)
        self.assertEqual(ctx.ssh.calls[-1], ("sh", "/sbin/umount /mnt6"))


if __name__ == "__main__":
    unittest.main()
