"""Data 卷 firmlink 目录：属主/权限不能被 cp -Rp 盖回源目录的值；认不清是不是同一个目录时不搬不删。"""
import os
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from core import log
from patches.system.macos12.rootfs import data_volume
from patches.system.macos12.rootfs.data_volume import DataVolume, FIRMLINKS, TEMPLATE, TOOL


class Session:
    def __init__(self, where=b"different\n"):
        self.where = where                      # src 和 dst 是不是同一个目录
        self.commands = []
        self.deployed = []

    def sh(self, command, check=True, timeout=None):
        self.commands.append(command)
        if command == f"cat {FIRMLINKS}":
            return b"/Applications\tApplications\n"
        if command.startswith('touch "'):
            return self.where
        if command.startswith(('test -d "/mnt6/Applications"', f'test -d "{TEMPLATE}/Applications"')):
            return b"yes\n"
        if command.startswith(f"chmod 755 {TOOL}"):
            return b"firmlinks: 1 set, 0 failed\n"
        if command.startswith("cd \"") and "echo \"$p\"" in command:
            return b""
        return b""

    def deploy_path(self, *args, **kwargs):
        self.deployed.append((args, kwargs))

    def sync(self):
        pass


class DataVolumeDirectoryPermissions(unittest.TestCase):
    def apply(self, session, keep_data=False):
        with tempfile.TemporaryDirectory() as tmp:
            mac = Path(tmp) / "macos"
            origin = mac / "Applications"
            origin.mkdir(parents=True)
            os.chmod(origin, 0o775)
            expected = os.stat(origin)

            ctx = types.SimpleNamespace(
                t={"volumes": {"single_volume": False}},
                installation=types.SimpleNamespace(mount_system=lambda: None,
                                                   mount_data=lambda: None),
                ssh=session,
                data_mount="/mnt7",
                keep_data=keep_data,
                mount_userland=lambda: str(mac),
            )
            with mock.patch("patches.lib.keys.systembag.ensure_systembag"), \
                    mock.patch.object(data_volume, "build_firmlinks", return_value="tool"), \
                    mock.patch.object(data_volume, "build", return_value=("layer", None)):
                DataVolume().apply(ctx)
        return expected

    def test_attributes_restored_after_copy(self):
        session = Session()
        expected = self.apply(session)
        copied = next(i for i, c in enumerate(session.commands) if "/bin/cp -Rp" in c)
        restored = f'/usr/sbin/chown {expected.st_uid}:{expected.st_gid} "/mnt7/Applications" && ' \
                   f'/bin/chmod 775 "/mnt7/Applications"'
        after = [c for c in session.commands[copied + 1:] if "Applications" in c]
        self.assertIn(restored, after)

    def test_template_only_fills_gaps_in_new_data(self):
        for keep in (False, True):
            session = Session()
            self.apply(session, keep)
            copies = [c.split("/bin/cp ")[1].split(" 2>")[0] for c in session.commands if "/bin/cp " in c]
            template = [] if keep else [f'-Rpn "{TEMPLATE}/Applications/." "/mnt7/Applications/"']
            self.assertEqual(copies, ['-Rp "/mnt6/Applications/." "/mnt7/Applications/"', *template])
            self.assertFalse([c for c in session.commands if "rm -rf" in c and TEMPLATE in c])

    def test_nothing_moved_unless_known_to_be_another_directory(self):
        for where in (b"same\n", b""):
            session = Session(where)
            try:
                self.apply(session)
            except log.Die:
                self.assertEqual(where, b"")
            self.assertFalse([c for c in session.commands if "/bin/cp -Rp" in c or "rm -rf" in c])


if __name__ == "__main__":
    unittest.main()
