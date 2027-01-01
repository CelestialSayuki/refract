"""Ramdisk.write_system：先整卷翻，不行再逐个文件写；要 firmlink 时不许退。"""
import unittest
from unittest import mock

from core.ramdisk import Ramdisk


class WriteSystemTests(unittest.TestCase):
    def session(self, image):
        rd = Ramdisk.__new__(Ramdisk)
        rd.write_system_image = mock.Mock(return_value=image)
        rd.deploy_path, rd.deploy_relative_paths = mock.Mock(), mock.Mock()
        return rd

    def test_image_first(self):
        rd = self.session(True)
        self.assertTrue(rd.write_system("/src", layer="/layer"))
        self.assertFalse(rd.write_system("/src"))
        rd.deploy_path.assert_not_called()

    def test_falls_back_to_files(self):
        rd = self.session(False)
        self.assertFalse(rd.write_system("/src", skip=["./a"], layer="/layer"))
        rd.deploy_path.assert_called_once_with("/src", "/mnt6", skip={"a"})
        rd.write_system("/src", ["a", "b"], skip=["a"])
        rd.deploy_relative_paths.assert_called_once_with("/src", ["b"], "/mnt6")

    def test_firmlinks_need_image(self):
        rd = self.session(False)
        with self.assertRaises(SystemExit):
            rd.write_system("/src", firmlinks={"a": "b"})
        rd.deploy_path.assert_not_called()


if __name__ == "__main__":
    unittest.main()
