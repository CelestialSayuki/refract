"""Tests for DataB residual filtering during systembag rebuild/finish."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from core import log
from patches.lib import systembag
from patches.lib.systembag import filter_residual


class FakeSsh:
    def __init__(self, paths, probe=b"empty\n"):
        self.paths = paths
        self.probe = probe
        self.commands = []

    def sh(self, command, check=True, **kwargs):
        self.commands.append(command)
        return self.probe if command.startswith("test -d") else self.paths


class ResidualFilterTests(unittest.TestCase):
    def test_empty_standard_dirs_are_ignored(self):
        ssh = FakeSsh(b"/mnt7/MobileAsset\n/mnt7/mobile\n/mnt7/keybags\n")
        self.assertEqual(filter_residual(ssh, ssh.paths), "/mnt7/keybags")
        self.assertEqual(len([c for c in ssh.commands if c.startswith("test -d")]), 2)

    def test_nonempty_standard_dir_is_still_a_residual(self):
        ssh = FakeSsh(b"/mnt7/mobile\n", probe=b"")
        self.assertEqual(filter_residual(ssh, ssh.paths), "/mnt7/mobile")

    def test_unknown_paths_are_never_ignored(self):
        ssh = FakeSsh(b"/mnt7/oldfile\n")
        self.assertEqual(filter_residual(ssh, ssh.paths), "/mnt7/oldfile")
        self.assertFalse(any(c.startswith("test -d") for c in ssh.commands))


class FrameworkProfileTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def ctx(self, raw, present=True):
        path = self.dir / "MobileKeyBag"
        if raw is not None:
            path.write_bytes(raw)

        class Ssh:
            def sh(_, command, **kwargs):
                return b"yes\n" if present else b""

            def pull_file(_, remote, local):
                return str(path)

        return SimpleNamespace(ssh=Ssh(), t={"ramdisk_version": "15.8.8"},
                               wk=lambda name: str(self.dir / name.replace("/", "_")))

    def test_missing_framework_stops(self):
        ctx = self.ctx(None)
        ctx.ssh.sh = lambda command: b"no\n"
        with self.assertRaises(log.Die) as failure:
            systembag.require_framework_profile(ctx)
        self.assertIn("未检测到", failure.exception.message)

    def test_empty_framework_probe_is_inconclusive(self):
        with self.assertRaises(log.Die) as failure:
            systembag.require_framework_profile(self.ctx(None, present=False))
        self.assertIn("无法确认文件是否存在", failure.exception.message)

    def test_framework_probe_propagates_ssh_reset(self):
        from unittest.mock import Mock
        ctx = self.ctx(None)
        ctx.ssh.sh = Mock(side_effect=log.Die(255))
        ctx.ssh.pull_file = Mock()
        with self.assertRaises(log.Die) as failure:
            systembag.require_framework_profile(ctx)
        self.assertEqual(failure.exception.code, 255)
        self.assertTrue(ctx.ssh.sh.call_args.kwargs.get("check", True))
        ctx.ssh.pull_file.assert_not_called()

    def test_unknown_layout_stops(self):
        with self.assertRaises(log.Die):
            systembag.require_framework_profile(self.ctx(bytes(0x20000)))

    def test_known_layout_passes(self):
        raw = bytearray(0x20000)
        for offset, before in (systembag.PRESERVE_BAG1[:2], *systembag.FORCE_NEW_VOLUME_COOKIE):
            raw[offset:offset + 4] = before
        systembag.require_framework_profile(self.ctx(bytes(raw)))

    def test_hashed_profile_is_selected_and_checked(self):
        import hashlib
        from unittest import mock
        edit = (0x100, bytes.fromhex("04008052"), bytes.fromhex("24008052"))
        raw = bytearray(0x20000)
        raw[0x100:0x104] = edit[1]
        digest = hashlib.sha256(raw).hexdigest()
        with mock.patch.dict(systembag.PROFILES, {digest: {"name": "测试版本", "edits": (edit,)}}):
            self.assertEqual(systembag.select_profile(bytes(raw))["name"], "测试版本")
            systembag.require_framework_profile(self.ctx(bytes(raw)))
            wrong = bytearray(raw)
            wrong[0x100] ^= 1
            wrong_digest = hashlib.sha256(wrong).hexdigest()
            systembag.PROFILES[wrong_digest] = {"name": "测试版本", "edits": (edit,)}
            with self.assertRaises(ValueError):
                systembag.select_profile(bytes(wrong))
            with self.assertRaises(log.Die):
                systembag.require_framework_profile(self.ctx(bytes(wrong)))


if __name__ == "__main__":
    unittest.main()
