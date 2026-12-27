"""lse_macho：编一个满是 LSE/CAS/LDAPR 的动态库，改写后不剩这类指令，在本机上跑出的结果与原来一样。"""
import ctypes
import platform
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

try:
    import capstone  # noqa: F401
    from patches.device.t7001.macos12.impl.rootfs import lse_macho
except ImportError:
    lse_macho = None

SOURCE = """
#include <stdatomic.h>
#include <stdint.h>
#define T(t, n) t add_##n(_Atomic t *p, t v) { return atomic_fetch_add(p, v); } \\
    t or_##n(_Atomic t *p, t v) { return atomic_fetch_or(p, v); } \\
    t and_##n(_Atomic t *p, t v) { return atomic_fetch_and(p, v); } \\
    t xor_##n(_Atomic t *p, t v) { return atomic_fetch_xor(p, v); } \\
    t swp_##n(_Atomic t *p, t v) { return atomic_exchange(p, v); } \\
    t cas_##n(_Atomic t *p, t v) { t e = 5; atomic_compare_exchange_strong(p, &e, v); return e; } \\
    t load_##n(_Atomic t *p, t v) { return atomic_load_explicit(p, memory_order_acquire) + v; }
T(uint8_t, 8) T(uint16_t, 16) T(uint32_t, 32) T(uint64_t, 64)
"""


@unittest.skipUnless(lse_macho and platform.system() == "Darwin" and platform.machine() == "arm64", "要 Apple Silicon 的 Mac 和 capstone")
class LseMacho(unittest.TestCase):
    def test_same_results_without_lse(self):
        with tempfile.TemporaryDirectory() as tmp:
            old, new = Path(tmp, "old.dylib"), Path(tmp, "new.dylib")
            Path(tmp, "a.c").write_text(SOURCE)
            subprocess.run(["clang", "-arch", "arm64", "-mcpu=apple-m1", "-O2", "-dynamiclib", "-Wl,-headerpad,0x200", "-Wl,-no_adhoc_codesign",
                            "-Wl,-no_fixup_chains",      # 新版 macOS 的 dyld 要求 chained fixups 的段数与实际一致；12.6 的不查
                            str(Path(tmp, "a.c")), "-o", str(old)], check=True)
            data, changed, left = lse_macho.convert(old.read_bytes())
            self.assertGreaterEqual(changed, 28)
            self.assertEqual(left, 0)
            self.assertEqual(lse_macho.convert(data)[1:], (0, 0))
            new.write_bytes(data)
            for lib in (old, new):
                subprocess.run(["codesign", "-s", "-", str(lib)], check=True, capture_output=True)
            a, b = ctypes.CDLL(str(old)), ctypes.CDLL(str(new))
            for bits, kind in ((8, ctypes.c_uint8), (16, ctypes.c_uint16), (32, ctypes.c_uint32), (64, ctypes.c_uint64)):
                for op in ("add", "or", "and", "xor", "swp", "cas", "load"):
                    for start in (0, 5, 0xA5A5A5A5A5A5A5A5, 2 ** 64 - 1):
                        for value in (0, 1, 5, 0x0123456789ABCDEF):
                            seen = []
                            for lib in (a, b):
                                f = getattr(lib, f"{op}_{bits}")
                                f.restype, f.argtypes = kind, (ctypes.c_void_p, kind)
                                cell = ctypes.create_string_buffer(struct.pack("<Q", start), 8)
                                seen.append((f(cell, value & (2 ** bits - 1)), cell.raw))
                            self.assertEqual(*seen, (op, bits, start, value))


if __name__ == "__main__":
    unittest.main()
