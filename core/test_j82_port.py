"""J82（iPad Air 2 蜂窝版）的离线端口配置。不需要设备或 Apple 固件。"""
import unittest
from types import SimpleNamespace

from core import bootlogo, target
from patches.system.macos12.rootfs import speaker_dsp
from ports.ipsw_sources import ipsw_for
from patches.system.macos12.rootfs import akd_identity


class J82PortTests(unittest.TestCase):
    def test_target_is_separate_from_j81(self):
        target_ = target.load("j82-macos12")
        self.assertEqual(target_["device"]["id"], "j82")
        self.assertEqual(target_["device"]["model"], "j82ap")
        self.assertEqual(target_["device"]["product"], "iPad5,4")
        self.assertEqual(target_["native"]["profile"], "j82")
        self.assertEqual(target_["gpu_source"], "j82")
        self.assertEqual(target_["slices"], {
            "system": 1, "data": 2, "baseband": 3, "hardware": 4, "preboot": 5, "update": 6})
        self.assertEqual(target_["derived"]["j82_dt"], "j82-19H422/DeviceTree")
        self.assertEqual(target_["derived"]["kernel"], "j82-19H422/KernelCache")
        self.assertEqual(ipsw_for("j82", "19H422"), "iPad_64bit_TouchID_15.8.8_19H422_Restore.ipsw")

    def test_boot_art_panel_exists(self):
        self.assertEqual(bootlogo.PANELS["j82"], bootlogo.PANELS["j81"])
        self.assertTrue(bootlogo.art_path("j82").endswith("1536x2048.png"))

    def test_akd_reports_the_board_model_not_j81(self):
        class Ctx:
            t = {"device": {"model": "j82ap"}}

        self.assertEqual(akd_identity.identity(Ctx()), {"model": "J82AP"})

    def test_speaker_params_use_j82_directory_with_same_file(self):
        ctx = SimpleNamespace(t={"device": target.device("j82")})
        self.assertEqual(speaker_dsp.ipad_params(ctx),
                         "Library/Audio/Tunings/J82/AU/j81-aufx-spp3-appl.plist")


if __name__ == "__main__":
    unittest.main()
