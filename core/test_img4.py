"""IMG4 拆装：换 ticket、改类型、换载荷都不能动到别的字节；压缩往返；坏数据要报错。"""
import random
import unittest

from core import img4, lz

TICKET, OTHER = b"\x30\x03abc", b"\x30\x82\x01\x00" + bytes(256)


def sample(size):
    """有长串重复也有随机字节。"""
    rnd = random.Random(size)
    return b"".join(bytes([rnd.randrange(256)]) * rnd.choice((1, 1, 2, 5, 40)) for _ in range(size))[:size]


class Img4Tests(unittest.TestCase):
    def test_sign_and_personalize(self):
        for size in (0, 1, 127, 128, 255, 256, 70000):
            raw = sample(size)
            signed = img4.sign(raw, "logo", TICKET)
            self.assertEqual((img4.kind(signed), img4.ticket(signed), img4.extract(signed)), ("logo", TICKET, raw))
            again = img4.personalize(signed, OTHER, "rtsc", raw + b"x")
            self.assertEqual((img4.kind(again), img4.ticket(again), img4.extract(again)), ("rtsc", OTHER, raw + b"x"))
            self.assertEqual(img4.personalize(again, TICKET, "logo", raw), signed)

    def test_split_stops_at_residue(self):
        a, b = img4.sign(b"1", "illb", TICKET), img4.sign(b"2", "logo", OTHER)
        for tail in (b"", bytes(64), b"\x30\x82\xff\xff" + bytes(32), b"\x30\x03abc" + bytes(8), b"\xff" * 9):
            self.assertEqual(img4.split(a + b + tail), [("illb", a), ("logo", b)])

    def test_kernel_with_watchtower(self):
        raw = sample(300000)
        packed = img4.compress_kernel(raw) + b"watchtower"
        signed = img4.sign(packed, "rkrn", TICKET)
        self.assertEqual((img4.extract(signed), img4.watchtower(signed)), (raw, b"watchtower"))
        broken = bytearray(packed)
        broken[img4.KERNEL_HEADER + 1000] ^= 0x55
        with self.assertRaises(ValueError):
            img4.extract(img4.sign(bytes(broken), "rkrn", TICKET))

    def test_lzss(self):
        for size in (0, 1, 2, 3, 17, 4096, 1 << 20):
            raw = sample(size)
            self.assertEqual(lz.lzss_decompress(lz.lzss_compress(raw), size), raw)


if __name__ == "__main__":
    unittest.main()
