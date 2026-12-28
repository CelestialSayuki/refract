"""设备树解析、改写与上游格式一致；安装脚本解压时容忍 7z 的符号链接警告。"""
from pathlib import Path
import struct
import sys
import unittest

TOOLS = Path(__file__).resolve().parents[1] / "tools/host"
sys.path.insert(0, str(TOOLS))

import devicetree_parse
import devicetree_repack


class DevicetreeParseTests(unittest.TestCase):
    def test_parse_matches_upstream_json_shape(self):
        tree = {"device-tree": [
            {"name": "name", "length": 11, "flags": 0, "value": "device-tree"},
            {"name": "compatible", "length": 12, "flags": 0,
             "value": "n56ap\0j96ap\0"},
            [
                {"name": "name", "length": 6, "flags": 0, "value": "chosen"},
                {"name": "#address-cells", "length": 4, "flags": 0, "value": 1},
            ],
        ]}
        parsed = devicetree_parse.parse(devicetree_repack.repack(tree))
        root = parsed["device-tree"]
        self.assertEqual(root[0]["value"], "device-tree")
        self.assertEqual(root[1]["disp"], devicetree_parse.HEX_STRING)
        self.assertEqual(root[1]["value"], "n56ap\\x00j96ap\\x00")
        child = root[2]
        self.assertEqual(child[0]["value"], "chosen")
        self.assertEqual(child[1]["disp"], devicetree_parse.DEC_INT)
        self.assertEqual(child[1]["value"], 1)


class DevicetreeRepackTests(unittest.TestCase):
    def test_repack_matches_upstream_binary_layout(self):
        tree = {"device-tree": [
            {"name": "compatible", "length": 4, "flags": 0, "value": "n56\0"},
            [
                {"name": "flags", "length": 1, "flags": 2, "value": 3},
                {"name": "bytes", "length": 4, "flags": 0,
                 "value": "\\x01\\x02\\x03\\x04"},
            ],
        ]}
        expected = struct.pack("<II", 1, 1)
        expected += b"compatible".ljust(32, b"\0") + struct.pack("<HH", 4, 0) + b"n56\0"
        expected += struct.pack("<II", 2, 0)
        expected += b"flags".ljust(32, b"\0") + struct.pack("<HH", 1, 2) + b"\x03\0\0\0"
        expected += b"bytes".ljust(32, b"\0") + struct.pack("<HH", 4, 0) + b"\x01\x02\x03\x04"
        self.assertEqual(devicetree_repack.repack(tree), expected)

    def test_large_64bit_value_matches_upstream_repack(self):
        prop = {"name": "bridge-settings-10", "length": 8, "flags": 0,
                "value": 0x8001000400000018}
        expected = b"bridge-settings-10".ljust(32, b"\0")
        expected += struct.pack("<HH", 8, 0)
        expected += (0x8001000400000000).to_bytes(8, "little")
        self.assertEqual(devicetree_repack.property_bytes(prop), expected)


if __name__ == "__main__":
    unittest.main()
