"""J81 macOS 12：kc.amfi_xml_entitlements 的原字节校验；新代码在本机上真跑一遍。"""
import platform
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

from patches.device.t7001.macos12.kc import amfi_xml_entitlements as amfi


class FakeKernel:
    CAVE = 0xfffffff005a41fa0
    BASES = (amfi.SITE, amfi.FLAG, amfi.NONE, amfi.TRANSMUTE, CAVE)
    SIZE = 64

    def offset(self, va, size=1):
        for i, base in enumerate(self.BASES):
            if base <= va and va + size <= base + self.SIZE:
                return self.SIZE * i + va - base
        raise ValueError(f"{va:#x}")

    def image(self):
        data = bytearray(self.SIZE * len(self.BASES))
        for i, word in enumerate((amfi.SITE_WORD, amfi.FLAG_WORD, amfi.NONE_WORD, amfi.TRANSMUTE_WORD)):
            struct.pack_into("<I", data, self.SIZE * i, word)
        return data


def branch(pc, word):
    return pc + 4 * ((word & 0x3FFFFFF) - ((word & 0x2000000) << 1))


# 代码原样放进来跑：run 摆好寄存器和栈，两个出口报告走了哪条路、w24、栈上的 DER 和长度
ASM = """
.text
.p2align 4
.globl _run
_run: stp x29, x30, [sp, #-0x40]!
  stp x20, x24, [sp, #0x10]
  str x3, [sp, #0x20]
  sub sp, sp, #0x60
  mov x20, x0
  mov x8, x1
  str x1, [sp, #0x48]
  str x2, [sp, #0x40]
  mov w24, #0x55
{code}
_der: mov w0, #1
  b 9f
_none: mov w0, #0
9: ldr x9, [sp, #0x80]
  ldr x10, [sp, #0x48]
  ldr x11, [sp, #0x40]
  stp x10, x11, [x9]
  str x24, [x9, #0x10]
  add sp, sp, #0x60
  ldp x20, x24, [sp, #0x10]
  ldp x29, x30, [sp], #0x40
  ret
"""
HARNESS = """
#include <stdint.h>
#include <stdio.h>
int mode, calls;
int transmute(void *blob, uint64_t *der, uint64_t *length) {        /* mode：0 失败；1 找不到 amfid（返回 1 但没有输出）；2 成功 */
    calls += blob == (void *)0xb10b;
    if (mode == 2) *der = 0xde40, *length = 72;
    return mode != 0;
}
int run(void *blob, uint64_t der, uint64_t length, uint64_t *out);
int main(void) {
    uint64_t o[3];
    if (run((void *)0xb10b, 0xabc0, 40, o) != 1 || calls || o[0] != 0xabc0 || o[1] != 40 || (uint32_t)o[2] != 0) return puts("own der"), 1;
    for (mode = 0; mode < 2; mode++)
        if (run((void *)0xb10b, 0, 0, o) != 0 || calls != mode + 1) return puts("failure"), 1;
    if (run((void *)0xb10b, 0, 0, o) != 1 || calls != 3 || o[0] != 0xde40 || o[1] != 72 || (uint32_t)o[2] != 1) return puts("success"), 1;
    puts("ok");
    return 0;
}
"""


class AmfiXmlEntitlements(unittest.TestCase):
    def test_hook_goes_to_the_cave_and_back(self):
        kernel = FakeKernel()
        data = kernel.image()
        amfi.apply_words(data, kernel, kernel.CAVE)
        site, flag = (struct.unpack_from("<I", data, kernel.offset(va))[0] for va in (amfi.SITE, amfi.FLAG))
        self.assertEqual((site >> 26, branch(amfi.SITE, site), flag), (5, kernel.CAVE, amfi.NEW_FLAG))
        words = struct.unpack_from(f"<{len(amfi.CODE)}I", data, kernel.offset(kernel.CAVE))
        for i, (word, code) in enumerate(zip(words, amfi.CODE)):
            if isinstance(code, tuple):
                self.assertEqual((branch(kernel.CAVE + 4 * i, word), word >> 26), (code[0], 5 | code[1] << 5))
            else:
                self.assertEqual(word, code)

    @unittest.skipUnless(platform.system() == "Darwin" and platform.machine() == "arm64", "要 Apple Silicon 的 Mac")
    def test_every_path(self):
        names = {amfi.TRANSMUTE: "_transmute", amfi.SITE + 4: "_der", amfi.NONE: "_none"}
        code = [f"  {'bl' if w[1] else 'b'} {names[w[0]]}" if isinstance(w, tuple) else f"  .long {w:#x}" for w in amfi.CODE]
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "a.s").write_text(ASM.format(code="\n".join(code)))
            Path(tmp, "a.c").write_text(HARNESS)
            subprocess.run(["clang", "-w", "-arch", "arm64", "-O1", f"{tmp}/a.c", f"{tmp}/a.s", "-o", f"{tmp}/a"], check=True)
            self.assertEqual(subprocess.run([f"{tmp}/a"], capture_output=True, text=True).stdout.strip(), "ok")

    def test_unexpected_code_is_refused(self):
        kernel = FakeKernel()
        for va in (*FakeKernel.BASES[:4], kernel.CAVE + amfi.CAVE_SIZE - 4):
            data = kernel.image()
            data[kernel.offset(va)] ^= 1
            before = bytes(data)
            with self.assertRaises(ValueError):
                amfi.apply_words(data, kernel, kernel.CAVE)
            self.assertEqual(data, before)


if __name__ == "__main__":
    unittest.main()
