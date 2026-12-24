"""rootfs.macos_tools（系统卷 /usr/libexec 的自编程序）里不碰设备的部分。"""
import importlib.util
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

os.environ.setdefault("REFRACT_DEVICE", "j81")

from core import log
from patches.system.macos12.rootfs import macos_tools


def _touch(root, rel):
    path = os.path.join(root, *rel.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    open(path, "wb").close()


class LayerCheck(unittest.TestCase):
    def check(self, *rels):
        with tempfile.TemporaryDirectory() as root:
            for rel in rels:
                if rel.endswith("/"):
                    os.makedirs(os.path.join(root, *rel.strip("/").split("/")), exist_ok=True)
                else:
                    _touch(root, rel)
            macos_tools._check_layer(root)

    def test_libexec_files_pass(self):
        self.check("usr/libexec/refract-osk", "usr/libexec/bkenrollfix.dylib")

    def test_firmlink_paths_rejected(self):
        for rel in ("Library/LaunchAgents/com.refract.osk.plist", "usr/local/libexec/x",
                    "usr/libexec/cups/x", "Library/"):
            with self.subTest(rel=rel), mock.patch("sys.stderr"):
                with self.assertRaises(log.Die):
                    self.check("usr/libexec/refract-osk", rel)


class Checkpoint(unittest.TestCase):
    def test_follows_source_digests(self):
        digests = {"a": "1", "b": "2"}
        fakes = [types.SimpleNamespace(__name__=n, source_digest=lambda n=n: digests[n]) for n in digests]
        with mock.patch.object(macos_tools, "_modules", return_value=fakes):
            before = macos_tools.MacosTools().checkpoint_version
            self.assertEqual(before, macos_tools.MacosTools().checkpoint_version)
            digests["b"] = "3"
            self.assertNotEqual(before, macos_tools.MacosTools().checkpoint_version)

    def test_overlay_runs_before_finish(self):
        patch = macos_tools.MacosTools()
        self.assertEqual((patch.layer, patch.role), ("rootfs", "overlay"))   # overlay 先于 finalize（rootfs.finish）


class TrustCacheModules(unittest.TestCase):
    @unittest.skipIf(sys.platform == "win32", "core.decmpfs 要用 macOS 的 libcompression")
    def test_listed_modules_exist(self):
        """构建时才按名字导入，写错或漏提交的模块平时看不出来。"""
        from patches.system.macos12.impl.rootfs import trustcache
        from ports import j81
        names = list(trustcache.SYSTEM_MODULES)
        for port in j81.PORTS.values():
            names += port.get("macos_extras", ())
        for name in names:
            with self.subTest(name):
                self.assertIsNotNone(importlib.util.find_spec(name))


if __name__ == "__main__":
    unittest.main()
