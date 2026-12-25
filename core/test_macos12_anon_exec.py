"""J81 macOS 12：kc.anon_exec 的原字节校验；两段新代码在本机上真跑一遍，对照规则。"""
import platform
import re
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

from patches.device.t7001.macos12.kc import anon_exec


class FakeKernel:
    CAVE = 0xfffffff005a41fa0
    EXEC = CAVE + anon_exec.CAVE_SIZE
    BASES = (anon_exec.FIRST, anon_exec.EXEC_FIRST, anon_exec.HAS_ENTITLEMENT, CAVE)
    SIZE = 512

    def offset(self, va, size=1):
        for i, base in enumerate(self.BASES):
            if base <= va and va + size <= base + self.SIZE:
                return self.SIZE * i + va - base
        raise ValueError(f"{va:#x}")

    def image(self, words=anon_exec.WORDS):
        data = bytearray(self.SIZE * len(self.BASES))
        struct.pack_into(f"<{len(words)}I", data, 0, *words)
        struct.pack_into("<4I", data, self.SIZE, *anon_exec.EXEC_WORDS)
        struct.pack_into("<I", data, 2 * self.SIZE, anon_exec.HAS_ENTITLEMENT_WORD)
        return data


def branch(pc, word):
    assert word >> 26 & 0x1F == 5, f"{word:#x} 不是 b/bl"
    return pc + 4 * ((word & 0x3FFFFFF) - ((word & 0x2000000) << 1))


# 两段代码原样放进来跑；_IOTaskHasEntitlement 换成下面的 has，返回到 back
HARNESS = """
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <stdlib.h>
int granted;
uint64_t has(void *task, const char *name) {
    if (task != (void *)0x7a5c) abort();
    int which = !strcmp(name, "com.apple.security.cs.allow-unsigned-executable-memory") ? 1
              : !strcmp(name, "com.apple.security.cs.disable-executable-page-protection") ? 2 : (abort(), 0);
    return 0xabcdef00 | ((granted & which) != 0);       /* 高位是垃圾：bool 只有低 8 位算数 */
}
int run_exec(uint32_t flags, void *proc);
int run_fault(uint64_t entry_bits, void *object_slot, void *real_map_slot);
int main(void) {
    uint64_t proc[4] = {0, 0, 0x7a5c, 0};
    for (int runtime = 0; runtime < 2; runtime++)
        for (granted = 0; granted < 4; granted++) {
            uint32_t flags = 0x26003301u & ~(1u << 16) | (uint32_t)runtime << 16;
            if (run_exec(flags, proc) != (runtime && !granted)) return printf("exec %d %d\\n", runtime, granted), 1;
        }
    for (int i = 0; i < 64; i++) {
        int exec = i & 1, jit = i >> 1 & 1, resilient = i >> 2 & 1, internal = i >> 3 & 1, strict = i >> 4 & 1, noise = i >> 5 & 1;
        static uint8_t object[256], map[256];
        void *o = object, *m = map;
        uint32_t low = noise ? 0xFFFFFFFFu : 0;
        uint32_t a = low & ~(1u << 16) | (uint32_t)internal << 16, b = low & ~(1u << 14) | (uint32_t)strict << 14;
        memcpy(object + 0x74, &a, 4);
        memcpy(map + 0x94, &b, 4);
        uint64_t bits = (noise ? 0xFFFFFFFF00000000ull | ~(1u << 9 | 1u << 23 | 1u << 26) : 0) | (uint64_t)exec << 9 | (uint64_t)jit << 23 | (uint64_t)resilient << 26;
        int want = jit || resilient || (exec && internal && !strict);
        if (run_fault(bits, &o, &m) != want) return printf("fault %d\\n", i), 1;
    }
    puts("ok");
    return 0;
}
"""
ASM = """
.text
.p2align 4
.globl _run_exec
_run_exec: stp x29, x30, [sp, #-0x40]!
  stp x19, x24, [sp, #0x10]
  mov x19, x1
  mov w24, #0x55
  b 1f
{exec}
1: b _exec_start
.globl _exec_back
_exec_back: mov w0, w24
  ldp x19, x24, [sp, #0x10]
  ldp x29, x30, [sp], #0x40
  ret
.p2align 4
.globl _run_fault
_run_fault: stp x29, x30, [sp, #-0x40]!
  mov x29, sp
  str x2, [x29, #0x20]
  mov x9, x0
  mov x13, x1
  mov w12, #0x4800000
{fault}
_fault_back: cset w0, ne
  ldp x29, x30, [sp], #0x40
  ret
"""


class AnonExec(unittest.TestCase):
    def test_hooks_go_to_the_caves_and_come_back(self):
        kernel = FakeKernel()
        data = kernel.image()
        anon_exec.apply_words(data, kernel, kernel.CAVE, kernel.EXEC)
        words = struct.unpack_from("<6I", data)
        self.assertEqual(words[:4] + words[5:], anon_exec.WORDS[:4] + anon_exec.WORDS[5:])
        self.assertEqual(branch(anon_exec.SITE, words[4]), kernel.CAVE)
        cave = struct.unpack_from(f"<{len(anon_exec.CODE) + 1}I", data, kernel.offset(kernel.CAVE))
        self.assertEqual(cave[:-1], anon_exec.CODE)
        self.assertEqual(cave[0], anon_exec.WORDS[4])           # 原来的 tst 还在
        self.assertEqual(branch(kernel.CAVE + 4 * len(anon_exec.CODE), cave[-1]), anon_exec.SITE + 4)
        site = struct.unpack_from("<4I", data, kernel.offset(anon_exec.EXEC_FIRST))
        self.assertEqual(site[:2] + site[3:], anon_exec.EXEC_WORDS[:2] + anon_exec.EXEC_WORDS[3:])
        self.assertEqual(branch(anon_exec.EXEC_SITE, site[2]), kernel.EXEC)
        count = len(anon_exec.EXEC_CODE)
        code = struct.unpack_from(f"<{count + 1}I", data, kernel.offset(kernel.EXEC))
        for i, word in enumerate(anon_exec.EXEC_CODE):
            if word is None:
                self.assertEqual((code[i] >> 31, branch(kernel.EXEC + 4 * i, code[i])), (1, anon_exec.HAS_ENTITLEMENT))
        self.assertEqual(branch(kernel.EXEC + 4 * count, code[-1]), anon_exec.EXEC_SITE + 4)

    @unittest.skipUnless(platform.system() == "Darwin" and platform.machine() == "arm64", "要 Apple Silicon 的 Mac")
    def test_both_pieces_follow_the_macos_rule(self):
        lines = ["_exec_start:"] + ["  bl _has" if w is None else f"  .long {w:#x}" for w in anon_exec.EXEC_CODE] + ["  b _exec_back"]
        lines += [f'  .asciz "{name}"' for name in anon_exec.NAMES.decode().split("\0")[:-1]] + ["  .p2align 2"]
        fault = [f"  .long {w:#x}" for w in anon_exec.CODE]
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "a.s").write_text(ASM.format(exec="\n".join(lines), fault="\n".join(fault)))
            Path(tmp, "a.c").write_text(HARNESS)
            subprocess.run(["clang", "-w", "-arch", "arm64", "-O1", f"{tmp}/a.c", f"{tmp}/a.s", "-o", f"{tmp}/a"], check=True)
            self.assertEqual(subprocess.run([f"{tmp}/a"], capture_output=True, text=True).stdout.strip(), "ok")

    def test_names(self):
        self.assertEqual(re.findall(rb"[^\0]+", anon_exec.NAMES)[1], anon_exec.NAMES[55:-1])

    def test_unexpected_code_is_refused(self):
        kernel = FakeKernel()
        used, used_exec, moved = kernel.image(), kernel.image(), kernel.image()
        used[kernel.offset(kernel.CAVE)] = 1
        used_exec[kernel.offset(kernel.EXEC) + anon_exec.EXEC_SIZE - 1] = 1
        moved[kernel.offset(anon_exec.HAS_ENTITLEMENT)] ^= 1
        for data in (kernel.image((0,) * 6), used, used_exec, moved):
            before = bytes(data)
            with self.assertRaises(ValueError):
                anon_exec.apply_words(data, kernel, kernel.CAVE, kernel.EXEC)
            self.assertEqual(data, before)


if __name__ == "__main__":
    unittest.main()
