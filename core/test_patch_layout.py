"""补丁目录的引用方向：device/ 下各芯片、各机型互不引用，通用层不引用 device/。"""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
REF = re.compile(r"\bpatches\.device\.(\w+)")


class PatchLayout(unittest.TestCase):
    def test_no_cross_device_reference(self):
        bad = []
        for path in sorted((ROOT / "patches").rglob("*.py")):
            relative = path.relative_to(ROOT / "patches").parts
            own = relative[1] if relative[0] == "device" else None
            bad += [f"{'/'.join(relative)} → {name}" for name in set(REF.findall(path.read_text())) if name != own]
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
