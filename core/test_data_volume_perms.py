"""Data 卷 firmlink 目录本身的属主/权限不能被 cp -Rp 盖回源目录的值。"""
import os
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from patches.system.macos12.rootfs import data_volume
from patches.system.macos12.rootfs.data_volume import DataVolume, FIRMLINKS, TOOL


class Session:
    def __init__(self):
        self.commands = []
        self.deployed = []

    def sh(self, command, check=True, timeout=None):
        self.commands.append(command)
        if command == f"cat {FIRMLINKS}":
            return b"/Applications\tApplications\n"
        if command.startswith("/usr/bin/stat -f %d:%i "):
            return b"1:1 2:2\n"
        if command.startswith('test -d "/mnt6/Applications"'):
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
    def test_attributes_restored_after_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            mac = Path(tmp) / "macos"
            origin = mac / "Applications"
            origin.mkdir(parents=True)
            os.chmod(origin, 0o775)
            expected = os.stat(origin)

            session = Session()
            ctx = types.SimpleNamespace(
                t={"volumes": {"single_volume": False}},
                installation=types.SimpleNamespace(mount_system=lambda: None,
                                                   mount_data=lambda: None),
                ssh=session,
                data_mount="/mnt7",
                mount_userland=lambda: str(mac),
            )
            with mock.patch("patches.lib.keys.systembag.ensure_systembag"), \
                    mock.patch.object(data_volume, "build_firmlinks", return_value="tool"), \
                    mock.patch.object(data_volume, "build", return_value=("layer", None)):
                DataVolume().apply(ctx)

            copied = next(i for i, c in enumerate(session.commands) if "/bin/cp -Rp" in c)
            restored = f'/usr/sbin/chown {expected.st_uid}:{expected.st_gid} "/mnt7/Applications" && ' \
                       f'/bin/chmod 775 "/mnt7/Applications"'
            after = [c for c in session.commands[copied + 1:] if "Applications" in c]
            self.assertIn(restored, after)


if __name__ == "__main__":
    unittest.main()
