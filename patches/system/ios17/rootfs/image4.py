"""17 的 libimage4 不再认 SHA1 的启动镜像（A7～A8X 都是）：选芯片时看到设备树的 crypto-hash-method 是 sha1 就给空指针，
后面直接读它，cryptexd 一启动就崩，launchd 反复拉起。改成给苹果自己留的 CHIP_AP_UNSUPPORTED：照样什么都不放行，但不崩。
"""
from core.patch import Patch
from patches.lib.epitaxy import isa

LIBRARY = "/usr/lib/libimage4.dylib"
SITE = 0x6570                                                     # 读出 crypto-hash-method 之后
CHIPS = 0x22bb266f8, 0x22bb24688                                  # CHIP_AP_SHA2_384、CHIP_AP_UNSUPPORTED
SHA2 = 0xd28d0e69, 0xf2a64c29, 0xf2c665a9, 0xf2e68709             # mov x9, #"sha2-384"
SHA1 = 0x528d0e69, 0x72a62c29                                     # mov w9, #"sha1"


def _words(words):
    return b"".join(w.to_bytes(4, "little") for w in words)


def edit(pc):
    """原来先比 sha1 再比 sha2-384，sha1 那边只有一条 mov x8, #0；调换次序，腾出取地址的两条。"""
    sha2, unsupported = CHIPS
    store, other = pc + 0x40, pc + 0x168
    beq = lambda at, to, cond=0: 0x54000000 | (to - at) // 4 << 5 | cond
    chip = lambda at, target: (isa.adrp(at, target, 8), isa.add_lo12(target, 8, 8))
    before = (0xb94023e8, *SHA1, 0x6b09011f, beq(pc + 16, pc + 60), 0xf94013e8, *SHA2, 0xeb09011f, beq(pc + 44, other, 1),
              *chip(pc + 48, sha2), isa.b(pc + 56, store), 0xd2800008)
    after = (0xf94013e8, *SHA2, 0xeb09011f, beq(pc + 24, pc + 56), *SHA1, 0x6b09011f, beq(pc + 40, other, 1),
             *chip(pc + 44, unsupported), isa.b(pc + 52, store), *chip(pc + 56, sha2))
    return pc, _words(before), _words(after)


class Image4(Patch):
    id = "rootfs.image4"
    layer = "rootfs"
    role = "overlay"
    note = "libimage4 遇到 SHA1 设备不再崩"

    def cache_edits(self, ctx, cache):
        return (edit(cache.images[LIBRARY].address + SITE),)

    def apply(self, ctx, art=None):
        """改动由 rootfs.dyld_cache 一起写。"""
