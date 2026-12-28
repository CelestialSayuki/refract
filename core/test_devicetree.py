"""设备树打包、解析逐字节还原；文字、整数、二进制各按约定的写法给出。"""
import unittest

from patches.lib.devicetree import pack, parse


class DeviceTreeTests(unittest.TestCase):
    def test_round_trip(self):
        root = [
            {"name": "name", "length": 12, "flags": 0, "value": "device-tree"},
            {"name": "compatible", "length": 12, "flags": 0, "value": "N56AP\\x00J96AP\\x00"},
            {"name": "empty", "length": 0, "flags": 0},
            {"name": "big", "length": 8, "flags": 0, "value": 0x1001000400000018},
            [
                {"name": "name", "length": 7, "flags": 0, "value": "chosen"},
                {"name": "#address-cells", "length": 4, "flags": 0, "value": 2},
                {"name": "reg", "length": 5, "flags": 0x8000, "value": "\\x01\\x5c\\xff\\x00\\x03"},
            ],
        ]
        data = pack(root)
        self.assertEqual(parse(data), {"device-tree": root})
        self.assertEqual(pack(parse(data)["device-tree"]), data)
        self.assertRaises(ValueError, parse, data + bytes(4))


if __name__ == "__main__":
    unittest.main()
