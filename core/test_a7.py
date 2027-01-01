"""A7 的 LLB 不能从默认 DFU 装：碰设备之前就要停下。不需要设备和固件。"""
import unittest
from types import SimpleNamespace
from unittest import mock

from core import llb
from core.context import load_target


class DefaultDfu(unittest.TestCase):
    def test_blocked_before_touching_device(self):
        for model in ("j71", "j72", "j85"):
            rd = mock.Mock()
            with self.assertRaises(SystemExit):
                llb.Llb(SimpleNamespace(t=load_target(f"{model}-ios15")), rd).dfu()
            self.assertEqual(rd.mock_calls, [])


if __name__ == "__main__":
    unittest.main()
