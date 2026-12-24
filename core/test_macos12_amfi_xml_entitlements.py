"""J81 macOS 12：kc.amfi_xml_entitlements 只改 cbz 的目标，寄存器不变，跳到"没有权限"那条路径。"""
import unittest

from patches.device.t7001.macos12.kc import amfi_xml_entitlements as amfi


def cbz(pc, word):
    """64 位 cbz：(寄存器, 目标)。"""
    assert word >> 24 == 0xB4, f"{word:#x} 不是 cbz x"
    imm = word >> 5 & 0x7FFFF
    return word & 31, pc + 4 * (imm - ((imm & 0x40000) << 1))


class AmfiXmlEntitlements(unittest.TestCase):
    def test_only_the_target_changes(self):
        old, new = cbz(amfi.SITE, amfi.OLD), cbz(amfi.SITE, amfi.NEW)
        self.assertEqual(old[0], new[0])
        self.assertGreater(old[1], amfi.SITE)
        self.assertEqual(new[1], 0xfffffff005ba9738)


if __name__ == "__main__":
    unittest.main()
