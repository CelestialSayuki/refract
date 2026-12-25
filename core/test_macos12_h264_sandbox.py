"""J81 macOS 12：H.264 硬解码（AppleVXD393）的沙盒规则加到 VideoToolbox 解码服务和 Safari 的 GPU 进程；旧层自动补上。"""
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("REFRACT_DEVICE", "j81")

from patches.device.t7001.macos12.impl.rootfs import ipados  # noqa: E402


class H264Sandbox(unittest.TestCase):
    def test_old_layer_gets_the_rule_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            mac, work = Path(tmp, "mac"), Path(tmp, "work")
            for rel in ipados.H264_SANDBOXES:
                (mac / rel).parent.mkdir(parents=True)
                (mac / rel).write_text("(version 1)\n(deny default)\n")
            (work / "root").mkdir(parents=True)
            ctx = SimpleNamespace(mount_userland=lambda: mac)
            info = {"cdhashes": ["a"]}
            for _ in range(2):                      # 重复执行结果不变
                info = ipados._add_h264_sandboxes(ctx, work, info)
            for rel in ipados.H264_SANDBOXES:
                text = (work / "root" / rel).read_text()
                self.assertTrue(text.startswith("(version 1)\n(deny default)\n"))
                self.assertEqual(text.count('"AppleVXD393UserClient"'), 1)
            self.assertEqual(json.loads((work / "ipados.json").read_text()), info)
            self.assertEqual(info, {"cdhashes": ["a"], "h264_sandbox": ipados._h264_sandbox_digest()})

    def test_safari_is_covered(self):
        self.assertTrue(any(rel.endswith("com.apple.WebKit.GPUProcess.sb") for rel in ipados.H264_SANDBOXES))


if __name__ == "__main__":
    unittest.main()
