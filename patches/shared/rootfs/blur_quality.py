"""毛玻璃按低画质算，和苹果给同代机型的一样。

苹果按机型名单定画质（17 的桌面按芯片，只认 A10、A10X）。12.5.8 的低画质名单里有全部 A7 iPad 和 iPhone 6 / 6 Plus，
停止支持后就从名单里删了，新系统上它们反而按最高画质算，比 A8、A10X 的 iPad 还高。
桌面（SpringBoardFoundation）不在名单上时取的值改成名单上机型的，毛玻璃框架（CoreMaterial）不再看名单。各机型改哪几项见 device/<SoC>。
"""
import struct

from core.overlay import SourceOverlay

BOARD = "/System/Library/PrivateFrameworks/SpringBoardFoundation.framework/SpringBoardFoundation"
MATERIAL = "/System/Library/PrivateFrameworks/CoreMaterial.framework/CoreMaterial"
FULL, LOW, MEDIUM, NOP = 0x52800c88, 0x52800148, 0x52800508, 0xd503201f         # mov w8, #100 / #10 / #40
# {系统: {项: (库, 相对 __text 的位置, 改成)}}。NOP 的是“不在名单上就跳走”
SITES = {
    "ios13": {"home": (BOARD, 0x3070c, MEDIUM), "material": (MATERIAL, 0xf190, NOP)},
    "ios14": {"home": (BOARD, 0x310f8, MEDIUM), "feather": (BOARD, 0x30fdc, LOW), "material": (MATERIAL, 0xf348, NOP)},
    "ios15": {"home": (BOARD, 0x530e0, LOW), "feather": (BOARD, 0x52f08, LOW), "animated": (BOARD, 0x52fc4, MEDIUM), "material": (MATERIAL, 0x13338, NOP)},
    "ios16": {"home": (BOARD, 0x39124, LOW), "feather": (BOARD, 0x38f9c, LOW), "animated": (BOARD, 0x39030, MEDIUM), "material": (MATERIAL, 0xfe58, NOP)},
    "ios17": {"board": (BOARD, 0x8284, NOP), "material": (MATERIAL, 0xc684, NOP)},
}


class BlurQuality(SourceOverlay):
    versions = tuple(SITES)
    note = "毛玻璃按同代机型的低画质算（新系统的名单里没有这台，会按最高画质算）"

    def parts(self, ctx):
        """改哪几项。"""
        return SITES[ctx.t["version"]]

    def cache_edits(self, ctx, cache):
        return self.located_edits(ctx, cache) if ctx.t["version"] in ("ios16", "ios17") else ()

    def located_edits(self, ctx, cache):
        out = []
        for part in self.parts(ctx):
            image, offset, new = SITES[ctx.t["version"]][part]
            at = cache.images[image].sections[("__TEXT", "__text")]["vm"] + offset
            before = bytes(cache.read(at, 4)) if new == NOP else struct.pack("<I", FULL)
            out.append((at, before, struct.pack("<I", new)))
        return tuple(out)
