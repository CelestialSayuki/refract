"""iPad Apps.app（rootfs.ipad_apps）：界面文字齐全，声明的文件类型和程序认的一致。"""
import re
import unittest

from core import patch, target
from patches.system.macos12.rootfs import ipad_apps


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
        self.assertIn(ipad_apps.__name__, str(target.load("j96-macos12")))          # 程序也要进信任缓存

    def test_document_types_are_declared(self):
        info = ipad_apps.info()
        declared = {t["UTTypeIdentifier"] for t in info["UTImportedTypeDeclarations"]}
        self.assertEqual({u for d in info["CFBundleDocumentTypes"] for u in d["LSItemContentTypes"]}, declared)


if __name__ == "__main__":
    unittest.main()
