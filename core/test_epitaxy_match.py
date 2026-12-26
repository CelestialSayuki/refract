"""epitaxy.match / epitaxy.carry：用手写的小“内核”检查配对、否决规则和地址搬运。"""
import struct
import unittest

from patches.lib.epitaxy.carry import Carrier
from patches.lib.epitaxy.match import Image, Matcher

RET = 0xd65f03c0
PUSH, POP = 0xa9bf7bfd, 0xa8c17bfd                      # stp/ldp x29,x30


def movz(rd, value):
    return 0x52800000 | value << 5 | rd


def bl(pc, target):
    return 0x94000000 | (target - pc) // 4 & 0x3ffffff


def image(base, functions):
    """functions = [[指令或 ("bl", 函数下标)]]，依次紧挨着放。"""
    starts, at = [], base
    for body in functions:
        starts.append(at)
        at += 4 * len(body)
    words = []
    for start, body in zip(starts, functions):
        for i, x in enumerate(body):
            words.append(bl(start + 4 * i, starts[x[1]]) if isinstance(x, tuple) else x)
    return Image({"m": [(base, struct.pack(f"<{len(words)}I", *words))]}, [], starts=starts), starts


UNIQUE = [PUSH, movz(0, 77), 0x8b010000, 0xcb020000, 0xaa030000, 0x9b047c00, 0xf9400000, POP, RET]


def event(code):
    return [0xf9401803, movz(2, code), 0xaa0003e1, RET]


class MatchTest(unittest.TestCase):
    def test_calls_propagate_and_constants_veto(self):
        caller = [PUSH, *UNIQUE[1:7], ("bl", 2), ("bl", 3), POP, RET]
        old, a = image(0xfffffff007000000, [UNIQUE, caller, event(1), event(16)])
        # 新内核在两个事件函数之间插了一个 8：只看位置会错开一格
        fresh = [PUSH, *UNIQUE[1:7], ("bl", 2), ("bl", 4), POP, RET]
        new, b = image(0xfffffff005000000, [UNIQUE, fresh, event(1), event(8), event(16)])
        pairs = Matcher(old, new).run().pairs
        self.assertEqual(pairs.get(a[0]), b[0])
        self.assertEqual(pairs.get(a[1]), b[1])
        self.assertIn(pairs.get(a[2]), (b[2], None))
        self.assertIn(pairs.get(a[3]), (b[4], None))


class CarryTest(unittest.TestCase):
    def test_address_inside_function(self):
        body = [PUSH, *UNIQUE[1:7], movz(1, 5), movz(2, 6), POP, RET]
        old, a = image(0xfffffff007000000, [UNIQUE, body])
        new, b = image(0xfffffff005000000, [UNIQUE, body[:1] + [0xaa0203e8] + body[1:]])          # 前面多了一条指令
        carry = Carrier(old, new, {a[1]: b[1]}, {})
        self.assertEqual(carry(a[1] + 0x20)[:2], (b[1] + 0x24, "原样"))
        self.assertIsNone(carry(a[0]).address)


if __name__ == "__main__":
    unittest.main()
