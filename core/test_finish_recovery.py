"""Data 卷清理后还有残留时要报错，不能接着写。"""
import unittest

from patches.system.ios13.rootfs.finish import RootfsFinish
from patches.lib.keys.systembag import DataBCleanupError, _wipe_data_b


class FakeSsh:
    def __init__(self, leftover=b"/mnt7/mobile/Library/dmd"):
        self.leftover = leftover
        self.commands = []

    def sh(self, command, check=True, **kwargs):
        self.commands.append(command)
        return self.leftover

    def require_sep(self):
        self.commands.append("require_sep")


class StrictRmSsh(FakeSsh):
    """Mimic ssh.sh(check=True) aborting when rm hits protected leftovers."""

    def sh(self, command, check=True, **kwargs):
        if check and "/bin/rm -rf" in command:
            raise AssertionError("cleanup must tolerate rm failures")
        return super().sh(command, check=check, **kwargs)


class DataBRecoveryTests(unittest.TestCase):

    def test_wipe_records_residual_when_rm_fails(self):
        ssh = StrictRmSsh(leftover=b"/mnt7/MobileAsset\n/mnt7/mobile")
        with self.assertRaises(DataBCleanupError):
            _wipe_data_b(ssh, "/mnt7")

    def test_finish_cleanup_records_residual_when_rm_fails(self):
        ssh = StrictRmSsh(leftover=b"/mnt7/MobileAsset\n/mnt7/mobile")
        with self.assertRaises(DataBCleanupError):
            RootfsFinish._clean_data_b(ssh, "/mnt7")


if __name__ == "__main__":
    unittest.main()
