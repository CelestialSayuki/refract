"""Refract.app 的翻译表：每种语言都要有界面和助手用到的每一条文字，多了少了都算错。"""
import re
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "patches/system/macos12/rootfs/refract_app"
STRING = r'"((?:[^"\\]|\\.)*)"'


class SettingsAppStrings(unittest.TestCase):
    def test_every_language_is_complete(self):
        text = "".join((SRC / f).read_text(encoding="utf-8") for f in ("main.m", "settings.m", "status.m"))
        used = set(re.findall(r"\bL\(@" + STRING + r"\)", text))
        used |= set(re.findall(r"\b(?:failed|finish)\(@" + STRING, text))
        used |= set(re.findall(r'(?:return|\?|:) @"((?=[a-zA-Z ]* )[^"\\]*)"', (SRC / "helper.m").read_text(encoding="utf-8")))
        used |= set(re.findall(r"return @" + STRING, (SRC / "intel.m").read_text(encoding="utf-8")))
        files = sorted((SRC / "strings").glob("*.strings"))
        self.assertGreaterEqual(len(files), 2)
        for f in files:
            rows = re.findall(rf"^{STRING} = {STRING};$", f.read_text(encoding="utf-8"), re.M)
            keys = [k for k, _ in rows]
            self.assertEqual(len(keys), len(set(keys)), f.name)
            self.assertEqual(set(keys), used, f.name)
            for k, v in rows:
                self.assertTrue(v.strip(), (f.name, k))
                self.assertEqual(re.findall(r"%[.\d]*[@df%]", k), re.findall(r"%[.\d]*[@df%]", v), (f.name, k))


if __name__ == "__main__":
    unittest.main()
