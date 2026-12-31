"""A7 iPad 装 macOS 12 的收尾：用到的 ramdisk 接口都存在、保留设备上的全局偏好、Hardware 目录放到 Data。"""
import plistlib
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from core.ramdisk import Ramdisk
from patches.device.s5l8960x.macos12.rootfs import finish
from patches.system.macos12.rootfs import firstboot


class A7Macos12Tests(unittest.TestCase):
    def test_finish(self):
        prefs = "/mnt6/Library/Preferences/.GlobalPreferences.plist"
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "usr/share/firmware").mkdir(parents=True)
            (Path(tmp) / "usr/share/firmlinks").write_text("/Users\tUsers\n")
            session = mock.Mock(spec_set=Ramdisk)
            replies = {f'test -f "{prefs}" && echo yes || true': b"yes\n",
                       f'cat "{prefs}"': plistlib.dumps({"AppleLocale": "ru_RU"})}
            session.sh.side_effect = lambda command, **_: replies.get(command, b"")
            ctx = SimpleNamespace(ssh=session, installation=mock.Mock(), donor_dir=tmp, mount_userland=lambda: tmp,
                                  im4m=mock.Mock(), data_mount="/mnt7", t={"version": "macos12"})
            with mock.patch.object(firstboot, "prepare"):
                finish.Finish().apply(ctx)

        def written(path):
            data, = [call.kwargs["data"] for call in session.sh.call_args_list if path in call.args[0] and "data" in call.kwargs]
            return data
        self.assertEqual(plistlib.loads(written(prefs))["AppleLocale"], "ru_RU")
        self.assertEqual(written("/mnt6/usr/share/firmlinks"),
                         b"/Users\tUsers\n/System/Volumes/Hardware\tSystem/Volumes/Hardware\n")


if __name__ == "__main__":
    unittest.main()
