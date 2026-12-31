"""kextport：共用一条 blraa 的每条路径都要换槽偏移；并在 vtable 对象尾巴里的静态表要照搬。"""
import struct
import unittest
from types import SimpleNamespace as NS

from capstone import CS_ARCH_ARM64, CS_MODE_ARM, Cs

from patches.system.macos12.kc.kextport.port import Obj, Port


def slot(off, disc):
    """add x8, x16, #off / ldr x9, [x16, #off] / movk x8, #disc, lsl #48"""
    return [0x91000000 | off << 10 | 16 << 5 | 8, 0xf9400000 | off // 8 << 10 | 16 << 5 | 9,
            0xf2e00000 | disc << 5 | 8]


VTABLE = [0xf9400270, 0xaa1303f1, 0xf2f9b431, 0xdac11a30]   # ldr x16,[x19]; mov x17,x19; movk 0xcda1; autda
CALL = 0xd73f0928                                           # blraa x9, x8


class SharedCall(unittest.TestCase):
    def edits(self, words):
        port = Port.__new__(Port)
        port._written, port.errors, port.dead_calls = {}, [], []
        table = {(0x1f0, 0x1111): 0xf0, (0x200, 0x2222): 0x100}
        port.disc = lambda off, disc: table[off, disc]
        md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
        md.detail = True
        ins = list(md.disasm(struct.pack(f"<{len(words)}I", *words), 0x1000))
        self.assertEqual(len(ins), len(words))
        out, i = {}, next(n for n, x in enumerate(ins) if x.mnemonic in ("blraa", "autia"))
        for path in port._joins(i, ins, port._jumps(ins)):
            port._vcall(path, len(path) - 1, out, shared=True)
        return {(pc - 0x1000) // 4: (w >> 10 & 0xfff) * 8 for pc, w in out.items()}

    def test_both_paths(self):
        # A 块: 取槽 0x1f0 后 b 到 blraa；B 块: 取槽 0x200 后落到 blraa
        a = VTABLE + slot(0x1f0, 0x1111)
        b = VTABLE + slot(0x200, 0x2222)
        words = a + [0x14000000 | len(b) + 1] + b + [CALL, 0xd65f03c0]
        self.assertEqual(self.edits(words), {5: 0xf0, 13: 0x100})

    def test_stored_member_function(self):
        # 取出虚函数存着、不当场调用（OSMemberFunctionCast）：autia x9, x8
        self.assertEqual(self.edits(VTABLE + slot(0x1f0, 0x1111) + [0xdac11109, 0xd65f03c0]), {5: 0xf0})


class VtableTail(unittest.TestCase):
    def test_table_after_vtable_is_data(self):
        port = Port.__new__(Port)
        port.names = {0x1000: ["__ZTV3Foo"], 0x2000: ["_table"]}
        # 0x1010 起两个槽，隔一个空字，再是被剥名的字符串指针表
        port.fs = NS(fixups={0x1010: NS(auth=True), 0x1018: NS(auth=True), 0x1028: NS(auth=False)})
        sec = ("__DATA_CONST", "__const")
        self.assertEqual(port._vtable_end(Obj("data", 0x1000, 0x1040, "__ZTV3Foo", sec)), 0x1020)
        self.assertEqual(port._vtable_end(Obj("data", 0x2000, 0x2040, "_table", sec)), 0x2000)


if __name__ == "__main__":
    unittest.main()
