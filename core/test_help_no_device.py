"""回归：没连设备、也没选过设备时（新克隆、CI），`refract.py --help` 要能用。"""
import os
import tempfile
import unittest
from unittest import mock

from core import target


class HelpWithoutDevice(unittest.TestCase):
    def test_falls_back_without_remembering(self):
        with tempfile.TemporaryDirectory() as directory:
            last = os.path.join(directory, "device")
            env = {k: v for k, v in os.environ.items() if k != target.DEVICE_ENV}
            with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(target, "LAST_DEVICE", last):
                with self.assertRaises(KeyError):
                    target.current()
                self.assertIn(target.for_help(), target.devices())
                self.assertFalse(os.path.exists(last))

    def test_keeps_chosen_device(self):
        name = target.devices()[-1]
        with mock.patch.dict(os.environ, {target.DEVICE_ENV: name}):
            self.assertEqual(target.for_help(), name)


if __name__ == "__main__":
    unittest.main()
