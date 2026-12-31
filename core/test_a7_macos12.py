"""A7 iPad 装 macOS 12 的收尾：用到的 ramdisk 接口都存在、保留设备上的全局偏好、Hardware 目录放到 Data。"""
import plistlib
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from core import log, target
from core.ramdisk import Ramdisk
from patches.device.s5l8960x.macos12.rootfs import finish
from patches.system.macos12.rootfs import firstboot, userland


class A7Macos12Tests(unittest.TestCase):
    def test_only_a7_needs_firmlinks_in_the_image(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "usr/share").mkdir(parents=True)
            (Path(tmp) / "usr/share/firmlinks").write_text("/AppleInternal\tAppleInternal\n/Users\tPeople")
            for name in ("j85", "j86", "j81"):
                with self.subTest(name=name):
                    ctx = SimpleNamespace(t=target.load(f"{name}-macos12"))
                    session = mock.Mock(spec_set=Ramdisk)
                    session.write_system_image.return_value = True
                    userland.deploy_base(ctx, session, tmp, "/mnt6")
                    links = session.write_system_image.call_args.kwargs["firmlinks"]
                    session.write_system_image.return_value = False
                    if name == "j81":
                        self.assertIsNone(links)
                        userland.deploy_base(ctx, session, tmp, "/mnt6")
                        session.deploy_relative_paths.assert_called_once()
                    else:
                        self.assertEqual(links, {"Users": "People", "System/Volumes/Hardware": "System/Volumes/Hardware"})
                        with self.assertRaises(log.Die):
                            userland.deploy_base(ctx, session, tmp, "/mnt6")
                        session.deploy_relative_paths.assert_not_called()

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
                                  im4m=mock.Mock(), data_mount="/mnt7", t=target.load("j86-macos12"))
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
