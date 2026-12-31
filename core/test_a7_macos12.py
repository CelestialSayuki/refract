"""A7 iPad 单卷装 macOS 12：收尾步骤用得到的 ramdisk 接口、设备树不指向原机 Data。"""
import plistlib
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from core import target
from core.ramdisk import Ramdisk
from patches.device.s5l8960x.macos12.dt.boot_volumes import BootVolumes
from patches.device.s5l8960x.macos12.rootfs import finish
from patches.lib.devicetree import add_prop, props
from patches.system.macos12.rootfs import firstboot


class A7Macos12Tests(unittest.TestCase):
    def test_finish_keeps_global_preferences(self):
        prefs = "/mnt6/Library/Preferences/.GlobalPreferences.plist"
        with tempfile.TemporaryDirectory() as donor:
            (Path(donor) / "usr/share/firmware").mkdir(parents=True)
            session = mock.Mock(spec_set=Ramdisk)
            replies = {f'test -f "{prefs}" && echo yes || true': b"yes\n",
                       f'cat "{prefs}"': plistlib.dumps({"AppleLocale": "ru_RU"})}
            session.sh.side_effect = lambda command, **_: replies.get(command, b"")
            ctx = SimpleNamespace(ssh=session, installation=mock.Mock(), donor_dir=donor,
                                  im4m=mock.Mock(), t={"volumes": {"single_volume": True}})
            with mock.patch.object(firstboot, "prepare"):
                finish.Finish().apply(ctx)
        written, = [call.kwargs["data"] for call in session.sh.call_args_list
                    if prefs in call.args[0] and "data" in call.kwargs]
        self.assertEqual(plistlib.loads(written)["AppleLocale"], "ru_RU")

    def test_single_volume_does_not_target_ios_data(self):
        for single in (True, False):
            t = target.load("j86-macos12")
            t["volumes"]["single_volume"] = single
            t["mounts"].update(system_b=1, data_b=2)
            system, data = [], []
            add_prop(system, "vol.fs_name", "System", 7)
            add_prop(data, "vol.fs_name", "Data", 5)
            fstab = [system, data]
            add_prop(fstab, "name", "fstab", 6)
            filesystems = [fstab]
            add_prop(filesystems, "name", "filesystems", 12)
            BootVolumes().edit(SimpleNamespace(t=t), [filesystems])
            self.assertEqual(props(system)["vol.fs_spec"], "/dev/disk1s1")
            self.assertEqual(props(data).get("vol.fs_spec"), None if single else "/dev/disk1s2")


if __name__ == "__main__":
    unittest.main()
