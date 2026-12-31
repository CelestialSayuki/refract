import struct
import unittest

from patches.system.macos11.kc.bluetooth import PACIBSP, POWER_CYCLE, POWER_OFF, POWER_ON, enclosing_function

NOP, PAC = struct.pack("<I", 0xd503201f), struct.pack("<I", PACIBSP)


class PowerFunctions(unittest.TestCase):
    def test_start_of_the_enclosing_function(self):
        code = PAC + NOP * 40 + PAC + NOP * 6 + POWER_CYCLE + NOP + PAC + NOP * 4 + POWER_OFF + PAC + NOP * 5 + POWER_ON
        self.assertEqual(enclosing_function(code, POWER_CYCLE), 41 * 4)
        self.assertEqual(enclosing_function(code, POWER_OFF), 52 * 4)
        self.assertEqual(enclosing_function(code, POWER_ON), 59 * 4)

    def test_refuses_missing_duplicate_or_far(self):
        one = PAC + NOP * 6 + POWER_CYCLE
        for code in (PAC + NOP, one + one, PAC + NOP * 40 + POWER_CYCLE):
            with self.assertRaises(ValueError):
                enclosing_function(code, POWER_CYCLE)


if __name__ == "__main__":
    unittest.main()
