"""Tests for the opt-in s5/DataB recreation recovery."""
import unittest
from unittest import mock

from patches.device.t7000.ios13.rootfs.finish import RootfsFinish
from patches.lib.systembag import DataBCleanupError, _wipe_data_b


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


class FakeCtx:
    def __init__(self, ssh):
        self.ssh = ssh
        self.slot = {"data": 5, "names": {"data": "DataB"}}

    def wk(self, name):
        return "/tmp/" + name


class DataBRecoveryTests(unittest.TestCase):
    def test_clean_raises_recoverable_error(self):
        with self.assertRaises(DataBCleanupError):
            RootfsFinish._clean_data_b(FakeSsh())

    def test_systembag_wipe_raises_recoverable_error(self):
        with self.assertRaises(DataBCleanupError):
            _wipe_data_b(FakeSsh())

    def test_wipe_records_residual_when_rm_fails(self):
        ssh = StrictRmSsh(leftover=b"/mnt7/MobileAsset\n/mnt7/mobile")
        with self.assertRaises(DataBCleanupError):
            _wipe_data_b(ssh)

    def test_finish_cleanup_records_residual_when_rm_fails(self):
        ssh = StrictRmSsh(leftover=b"/mnt7/MobileAsset\n/mnt7/mobile")
        with self.assertRaises(DataBCleanupError):
            RootfsFinish._clean_data_b(ssh)

    def test_recreate_uses_only_s5(self):
        ctx = FakeCtx(FakeSsh())
        from core.apfs import NAME_OFF
        sb = bytearray(4096)
        sb[NAME_OFF:NAME_OFF + 5] = b"DataB"
        with mock.patch("core.apfs.Apfs.volumes", return_value=[(5, 0, sb)]), \
                mock.patch("patches.device.t7000.ios13.rootfs.finish.wipe_slice") as wipe, \
                mock.patch("core.slots.mutate"):
            RootfsFinish._recreate_data_b(ctx)
        wipe.assert_called_once_with(ctx, ctx.ssh, 5)

    def test_recreate_rejects_mismatched_device_volume(self):
        ctx = FakeCtx(FakeSsh())
        with mock.patch("core.apfs.Apfs.volumes", return_value=[(5, 0, bytes(4096))]), \
                mock.patch("patches.device.t7000.ios13.rootfs.finish.wipe_slice") as wipe:
            with self.assertRaises(SystemExit):
                RootfsFinish._recreate_data_b(ctx)
        wipe.assert_not_called()

    def test_gui_flag_is_forwarded(self):
        from gui import Handler
        args = Handler._build_args(None, {"stage": "all", "system": "13-1",
                                          "recreatedb": True})
        self.assertIn("--recreate-data-b", args)


if __name__ == "__main__":
    unittest.main()
