"""kairos / Kernel64Patcher 内置实现：在工具二进制与缓存素材都在时，断言逐字节一致。

core/ibootpatch.py 和 core/kpatch.py 取代了 dualra1n 的 kairos(-d) 与 Kernel64Patcher(-b13 -n)。
二进制或素材缺失时跳过（CI 的精简检出里没有这些大文件）。
"""
import subprocess
import unittest
from pathlib import Path

from core import ibootpatch, kpatch

REPO = Path(__file__).resolve().parent.parent
K64_BIN = REPO / "tools/dualra1n/binaries/Darwin/Kernel64Patcher"
KAIROS_BIN = REPO / "tools/dualra1n/binaries/Darwin/kairos"
KERNEL13 = REPO / "ipsw/cache/derived/firmware/j96-17H35/kernel.raw"
IBEC = REPO / "state/j72/iboot-16H88/iBEC.dec"


def _run(binary, inp, args, tmp):
    out = tmp / "out"
    subprocess.run([str(binary), str(inp), str(out), *args],
                   capture_output=True, check=True)
    return out.read_bytes()


class ToolPatcherParity(unittest.TestCase):
    @unittest.skipUnless(K64_BIN.exists() and KERNEL13.is_file(),
                         "需要 Kernel64Patcher 与 iOS 13 内核缓存")
    def test_kernel64patcher_b13_n(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            gold = _run(K64_BIN, KERNEL13, ["-b13", "-n"], Path(d))
        mine = kpatch.patch(KERNEL13.read_bytes(), ["-b13", "-n"])
        self.assertEqual(mine, gold)

    @unittest.skipUnless(KAIROS_BIN.exists() and IBEC.is_file(),
                         "需要 kairos 与解密 iBEC")
    def test_kairos_rootdev(self):
        import tempfile
        data = IBEC.read_bytes()
        for part in (0, 1, 5, 8, 10, 15):
            with tempfile.TemporaryDirectory() as d:
                gold = _run(KAIROS_BIN, IBEC, ["-d", str(part)], Path(d))
            self.assertEqual(ibootpatch.set_rootdev(data, part), gold,
                             f"-d {part} 不一致")


if __name__ == "__main__":
    unittest.main()
