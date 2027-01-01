"""iPad Apps.app（rootfs.ipad_apps）：界面文字齐全，声明的文件类型和程序认的一致。"""
import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from core import patch, target
from patches.system.macos12.rootfs import ipad_apps, layer, trustcache


class IpadAppsTests(unittest.TestCase):
    def test_every_language_translates_every_text(self):
        code = "".join((ipad_apps.SRC / name).read_text() for name in ("main.m", "convert.m"))
        used = set(re.findall(r'(?:\bL\(|step\(|fail\([^,]*, )@"((?:[^"\\]|\\.)*)"', code)) | {"This app is damaged.", "iPad Apps"}
        for path in (ipad_apps.SRC / "strings").glob("*.strings"):
            table = dict(re.findall(r'^"(.*?)" = "(.*?)";$', path.read_text(), re.M))
            self.assertEqual(set(table), used, path.name)

    def test_step_is_selected(self):
        patch.discover(target.load("j96-macos12"))
        self.assertIn("rootfs.ipad_apps", [p.id for p in patch._REGISTRY])
        self.assertIn("rootfs.ipad_gles", [p.id for p in patch._REGISTRY])

    def test_selected_layers_are_trusted(self):
        """选中的层装上去，程序就得在信任缓存里；各机型都一样。"""
        ctx = SimpleNamespace(t=target.load("j85-macos12"), wk=lambda name: f"{work}/{name}")
        with tempfile.TemporaryDirectory() as work:
            (Path(work) / "macos-cdhashes.txt").write_text("")
            layers = [p for p in patch.select(ctx.t)["rootfs"] if isinstance(p, layer.Layer)]
            hashes = {type(p): f"{i:040x}" for i, p in enumerate(layers, 1)}
            fixed = mock.Mock(build=lambda ctx: (None, []))
            with mock.patch.object(trustcache, "stock", lambda ctx: (bytes(16), {})), \
                    mock.patch.object(trustcache.userland, "build", lambda ctx: Path(work) / "out"), \
                    mock.patch.object(trustcache.importlib, "import_module", lambda name: fixed), \
                    mock.patch.object(trustcache.patch, "select", lambda t: {"rootfs": layers}):
                for p in layers:
                    p.build = lambda ctx, h=hashes[type(p)]: (None, [h])
                raw = Path(trustcache.build(ctx)).read_bytes()
        self.assertIn("rootfs.ipad_apps", [p.id for p in layers])
        for h in hashes.values():
            self.assertIn(bytes.fromhex(h), raw)

    def test_document_types_are_declared(self):
        info = ipad_apps.info()
        declared = {t["UTTypeIdentifier"] for t in info["UTImportedTypeDeclarations"]}
        self.assertEqual({u for d in info["CFBundleDocumentTypes"] for u in d["LSItemContentTypes"]}, declared)


if __name__ == "__main__":
    unittest.main()
