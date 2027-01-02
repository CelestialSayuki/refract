"""Linux 上顶替 codesign 的 tools/host/codesign：参数解析与传给 ldid 的内容。"""
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path
import subprocess
import unittest
from unittest import mock

PATH = Path(__file__).resolve().parents[1] / "tools/host/codesign"
loader = SourceFileLoader("linux_codesign", str(PATH))
codesign = module_from_spec(spec_from_loader(loader.name, loader))
loader.exec_module(codesign)


class LinuxCodesign(unittest.TestCase):
    def sign(self, *args, info=None):
        calls = []

        def ldid(argv, check=True):
            calls.append([str(a) for a in argv])
            text = (info or "").encode() if argv[0] == "-h" else b""
            return subprocess.CompletedProcess(argv, argv[0] == "-h" and info is None, text, b"")

        with mock.patch.object(codesign, "run_ldid", ldid):
            codesign.main(["-s", "-", "-f", *args, "tool"])
        return calls[-1]

    def test_requirements_are_always_passed(self):
        # 不传 -Q 的话 ldid 会写出 ad-hoc 程序满足不了的 designated requirement
        self.assertTrue([a for a in self.sign() if a.startswith("-Q")])

    def test_identifier_option_wins_over_preserved(self):
        for option in (["--identifier", "a.b"], ["--identifier=a.b"], ["-i", "a.b"]):
            self.assertIn("-Ia.b", self.sign("--preserve-metadata=identifier", *option, info="Identifier=old\n"))
        self.assertIn("-Iold", self.sign("--preserve-metadata=identifier", info="Identifier=old\n"))

    def test_preserving_from_an_unsigned_file(self):
        self.assertFalse([a for a in self.sign("--preserve-metadata=identifier,flags") if a.startswith("-I")])


if __name__ == "__main__":
    unittest.main()
