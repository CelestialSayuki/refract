"""J81 macOS 12：H.264 硬件编解码的沙盒规则加到 VideoToolbox 的服务和 Safari 的 GPU 进程；旧层自动补上。编码器 bundle 的声明。"""
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("REFRACT_DEVICE", "j81")

from patches.device.t7001.macos12.impl.rootfs import ipados  # noqa: E402


RULES = {**dict.fromkeys(ipados.H264_SANDBOXES, "AppleVXD393UserClient"),
         **dict.fromkeys(ipados.H264_ENC_SANDBOXES, "AppleAVEUserClient")}


class H264Sandbox(unittest.TestCase):
    def test_old_layer_gets_the_rule_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            mac, work = Path(tmp, "mac"), Path(tmp, "work")
            for rel in RULES:
                (mac / rel).parent.mkdir(parents=True)
                (mac / rel).write_text("(version 1)\n(deny default)\n")
            (work / "root").mkdir(parents=True)
            ctx = SimpleNamespace(mount_userland=lambda: mac)
            info = {"cdhashes": ["a"]}
            for _ in range(2):                      # 重复执行结果不变
                info = ipados._add_h264_sandboxes(ctx, work, info)
            for rel, client in RULES.items():
                text = (work / "root" / rel).read_text()
                self.assertTrue(text.startswith("(version 1)\n(deny default)\n"))
                self.assertEqual(text.count(f'"{client}"'), 1)
            self.assertEqual(json.loads((work / "ipados.json").read_text()), info)
            self.assertEqual(info, {"cdhashes": ["a"], "h264_sandbox": ipados._h264_sandbox_digest()})

    def test_safari_is_covered(self):
        self.assertTrue(any(rel.endswith("com.apple.WebKit.GPUProcess.sb") for rel in ipados.H264_SANDBOXES))

    def test_encoder_wins_over_the_m1_one(self):
        """M1 的 AppleVideoEncoder：评级 400、ID com.apple.videotoolbox.videoencoder.ave.avc；要排在它前面且不同名。"""
        impl, = ipados.H264_ENC_INFO["CMClassImplementations"]
        self.assertGreater(impl["CMMatchingInfo"]["VTRating"], 400)
        self.assertNotEqual(impl["CMClassImplementationID"], "com.apple.videotoolbox.videoencoder.ave.avc")

    def test_every_library_has_its_place(self):
        for library, (bundle, shims, info, _) in ipados.H264_BUNDLES.items():
            self.assertIn(library, ipados.LIBRARIES)
            self.assertEqual(ipados.PLACE[library], f"/{bundle}/Contents/MacOS/{info['CFBundleExecutable']}")
            self.assertTrue(all(path.startswith(f"/{bundle}/") for path, _ in shims.values()))


if __name__ == "__main__":
    unittest.main()
