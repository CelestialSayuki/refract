"""iPad mini 2 两个机型的 macOS 配置。用临时目录测试，不连接设备。"""
import plistlib
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from core import bootlogo, firmware, img4, target
from core.context import Context
from patches.device.s5l8960x.macos12.dt.boot_volumes import BootVolumes
from patches.device.s5l8960x.macos12.rootfs import finish, ipados
from patches.lib import devicetree
from patches.lib.devicetree import add_prop, props
from patches.system.macos12.rootfs import layer
from ports.ipsw_sources import ipsw_for


class J86PortTests(unittest.TestCase):
    def test_cellular_identity_and_sources(self):
        self.assertEqual(target.versions("j86"), {"macos12": "j86-macos12"})
        t = target.load("j86-macos12")
        self.assertTrue(t["experimental"])
        self.assertTrue(t["volumes"]["single_volume"])
        self.assertEqual(t["native"]["profile"], "j86")
        self.assertNotIn("j85", t["source_profiles"])
        self.assertEqual(t["source_profiles"]["j86"]["ipsw"], ipsw_for("j86", "16H88"))
        self.assertEqual(t["source_profiles"]["j96"]["ipsw"], ipsw_for("j96", "19H422"))
        self.assertEqual(t["device"]["model"], "j86ap")
        self.assertEqual(t["device"]["product"], "iPad4,5")
        self.assertEqual(t["device"]["touch"], "multi-touch,j85")
        self.assertEqual(t["device"]["baseband"], "Mav7Mav8")
        self.assertNotIn("baseband", t["features"])
        self.assertNotIn("baseband", target.device("j85"))
        self.assertIn("usr/local/standalone/firmware/Baseband/Mav7Mav8", target.device("j86")["donor_whitelist"])
        self.assertEqual(bootlogo.PANELS["j86"], (1536, 2048))

    def test_board_matches_native_ipsw_when_available(self):
        board = target.device("j86")
        native = board["native"]
        path = Path(firmware.local_ipsw(native["ipsw"]))
        if not path.is_file():
            self.skipTest("需要本地的 iOS 12.5.8 IPSW")
        with zipfile.ZipFile(path) as archive:
            def member(key):
                return firmware.member(archive, native["profile"], key, native["build"])

            self.assertEqual(member("OS"), native["rootfs_entry"])
            self.assertIn(board["baseband"], member("BasebandFirmware"))
            tree = devicetree.parse(img4.extract(archive.read(member("DeviceTree"))))["device-tree"]
        self.assertEqual(props(tree)["model"], board["product"])
        self.assertEqual(props(tree)["target-type"], board["id"].upper())
        product = props(devicetree.find_top_node(tree, "product"))
        self.assertEqual(devicetree.decode(product["product-id"]).hex(), board["product_id"])
        compat = {props(node).get("compatible") for node in devicetree.walk(tree)}
        self.assertTrue({board["touch"], "baseband,n41", "audio-control," + board["amp"]} <= compat)

    def test_bluetooth_hid_is_local_to_j86(self):
        from patches.system.macos12.kc.kextport import build
        from patches.system.macos12.kc.kextport.kextport import Kextport

        # 同一进程先建 J86 再建 J85，不能把 J86 的驱动带到共用 A7 配置的机型。
        hid = "com.apple.driver.IOBluetoothHIDDriver"
        with mock.patch.object(build, "build", autospec=True) as assemble:
            for board in ("j86", "j85", "j81"):
                with self.subTest(board=board):
                    ctx = SimpleNamespace(t=target.load(board + "-macos12"), derived=mock.Mock())
                    Kextport().build(ctx, "kernel", "work")
                    bundles = (*build.WHOLE, *assemble.call_args.kwargs["extra_kexts"])
                    self.assertIn("com.apple.iokit.IOBluetoothFamily", bundles)
                    self.assertEqual(bundles.count(hid), 1 if board == "j86" else 0)
                    self.assertNotIn("com.apple.driver.AppleHSBluetoothDriver", bundles)

    def test_board_files_in_shared_workdir(self):
        # 即使进程选中别的设备，也必须按本次构建的目标取蓝牙配置和触摸文件。
        with tempfile.TemporaryDirectory() as work, mock.patch.object(target, "current", return_value="j85"):
            source = Path(work) / "ios12"
            (source / ipados.MT_FIRMWARE).mkdir(parents=True)

            @layer.overlay(lambda ctx: f"macos-{ctx.native}-ipados", __file__)
            def make(ctx, root):
                ipados._board_files(ctx, source, root)
                return []

            for board, product in (("j85", "iPad4,4"), ("j86", "iPad4,5")):
                name = board.upper() + ".mtprops"
                (source / ipados.MT_FIRMWARE / name).write_text(board)
                ctx = Context(board + "-macos12", workdir=work)
                root, _ = make(ctx)
                self.assertEqual([p.name for p in (root / ipados.MT_FIRMWARE).iterdir()], [name])
                self.assertEqual((root / ipados.MT_FIRMWARE / name).read_text(), board)
                self.assertEqual(plistlib.loads((root / ipados.BT_STACK).read_bytes()),
                                 {product: {"BaudRate": ipados.BT_BAUD}})

    def test_finish_preserves_global_preferences_with_ramdisk_api(self):
        from core.online import Recorder
        from core.ramdisk import Ramdisk
        from patches.system.macos12.rootfs import firstboot

        prefs = "/mnt6/Library/Preferences/.GlobalPreferences.plist"
        for original in (None, {"AppleLocale": "ru_RU", "CAEnableIOSurfaceCompression": True}):
            with self.subTest(original=original), tempfile.TemporaryDirectory() as donor:
                (Path(donor) / "usr/share/firmware").mkdir(parents=True)
                session = mock.Mock(spec_set=Ramdisk)
                # 读取命令也须能被在线更新识别；未知命令在 Recorder 里会返回空串。
                def read(command):
                    path = prefs.removeprefix("/mnt6")
                    if command == f'test -f "{path}" && echo yes || true':
                        return b"yes\n" if original else b""
                    self.assertEqual(command, f'cat "{path}"')
                    self.assertIsNotNone(original)
                    return plistlib.dumps(original)

                session.sh.side_effect = Recorder(read, "/mnt7").sh
                ctx = SimpleNamespace(ssh=session, installation=mock.Mock(), donor_dir=donor,
                                      im4m=mock.Mock(), t={"volumes": {"single_volume": True}})
                with mock.patch.object(firstboot, "prepare") as prepare, mock.patch.object(firstboot, "init_data") as data:
                    finish.Finish().apply(ctx)
                prepare.assert_called_once_with(ctx, None)
                data.assert_not_called()
                written, = [call.kwargs["data"] for call in session.sh.call_args_list
                            if prefs in call.args[0] and "data" in call.kwargs]
                self.assertEqual(plistlib.loads(written), {**(original or {}),
                                                           "CAEnableIOSurfaceCompression": False,
                                                           "CAEnableFramebufferCompression": False})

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
