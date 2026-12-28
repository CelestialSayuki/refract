"""patches/lib/epitaxy/emit：漏搬必须报错，写回只动该动的地方。"""
import base64
import struct
import types
import unittest

import numpy as np

from patches.lib.epitaxy import emit

BASE = 0xfffffff005000000


def kernel(slots=(), entries=b"<dict/>"):
    xml = (b"<dict><key>_PrelinkInfoDictionary</key><array>" + entries + b"</array>"
           b"<key>_PrelinkLinkKASLROffsets</key><data>AAAAAA==</data></dict>")
    return types.SimpleNamespace(
        xml=xml, slot_array=lambda: np.array(slots, np.uint64), offset=lambda va, size=1: va - BASE,
        segs=[dict(name="__PRELINK_TEXT", vm=BASE, fo=0, fs=0x1000),
              dict(name="__PRELINK_INFO", vm=BASE + 0x1000, fo=0x1000, fs=0x400)])


class EmitTests(unittest.TestCase):
    def test_unplaced_segment_with_content_is_an_error(self):
        raw = struct.pack("<II16sQQQQiiII", 0x19, 72, b"__DATA_CONST", 1, 0x10, 0, 0x10, 1, 1, 0, 0)
        with self.assertRaises(ValueError):
            emit.empty_segment(raw)
        linkedit = raw.replace(b"__DATA_CONST", b"__LINKEDIT\0\0")
        self.assertEqual(emit.empty_segment(linkedit)[24:56], bytes(32))

    def test_slots_are_appended_or_sorted_and_never_duplicated(self):
        k = kernel([BASE + 0x40])
        for sort, want in ((False, [0x40, 0x20]), (True, [0x20, 0x40])):
            xml = emit.with_slots(k, [BASE + 0x20], sort)
            table = base64.b64decode(xml.split(b"<data>")[1].split(b"</data>")[0])
            self.assertEqual(list(struct.unpack("<3I", table)), [2] + want)
        with self.assertRaises(ValueError):
            emit.with_slots(k, [BASE + 0x40])
        with self.assertRaises(ValueError):
            emit.with_slots(k, [BASE - 8])

    def test_entry_goes_first_or_last_past_nested_arrays(self):
        xml = kernel(entries=b"<dict><key>a</key><array><string>x</string></array></dict>").xml
        self.assertIn(b"<array>NEW<dict>", emit.insert_entries(xml, b"NEW"))
        self.assertIn(b"</dict>NEW</array>", emit.insert_entries(xml, b"NEW", append=True))

    def test_plist_overflow_is_an_error(self):
        data = bytearray(0x1400)
        with self.assertRaises(ValueError):
            emit.store_plist(kernel(), data, b"x" * 0x401)
        self.assertEqual(data, bytes(0x1400))

    def test_split_pieces_share_one_buffer(self):
        pieces = [dict(name="__TEXT_EXEC", old=0x100, size=4, new=BASE + 8),
                  dict(name="__TEXT_EXEC", old=0x104, size=4, new=BASE)]
        data = bytearray(16)
        emit.store_pieces(kernel(), data, {"__TEXT_EXEC": b"AAAABBBB"}, pieces)
        self.assertEqual(bytes(data), b"BBBB\0\0\0\0AAAA\0\0\0\0")


if __name__ == "__main__":
    unittest.main()
