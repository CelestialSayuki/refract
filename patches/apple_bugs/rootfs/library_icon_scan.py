"""手指每次按下，桌面都要把 App 资源库的搜索列表整个走一遍，慢的机器上翻页、点按会顿。

按下时要问“有没有图标开着长按菜单”，会列出所有正在显示的图标。-[SBHLibraryViewController enumerateDisplayedIconViewsUsingBlock:] 列子页面时
没带“只看可见的”选项，没在搜索时也去走搜索列表，每个图标都要转一遍拼音。补上选项：在搜索就只看搜索列表，没在搜索就只看打开的那页。
块的标志改用一条指令直接填，省下来的位置放选项。
"""
import struct

from core.overlay import SourceOverlay
from patches.apple_bugs.rootfs.storage_app_name import selector
from patches.lib.epitaxy import isa

IMAGE = "/System/Library/PrivateFrameworks/SpringBoardHome.framework/SpringBoardHome"
METHOD = b"enumerateIconViewQueryableChildrenWithOptions:usingBlock:"
# 从取块标志开始的位置、METHOD 的调用桩，相对 __text。15 没有调用桩，方法名的地址直接写在代码里
SITES = {"ios15": (0x32e90, None), "ios16": (0x27b60, 0x2f1770), "ios17": (0x12fa0, 0x31fc98)}
STORE_FLAGS, BLOCK_IN_X3, VISIBLE_ONLY = 0xf9000be8, 0x910023e3, 0xd2800022     # str x8, [sp, #0x10]；add x3, sp, #8；mov x2, #1


class LibraryIconScan(SourceOverlay):
    id = "apple.library_icon_scan"
    versions = tuple(SITES)
    note = "手指按下时不再走一遍没打开的 App 资源库搜索列表"

    def edits(self, ctx, cache):
        site, stub = SITES[ctx.t["version"]]
        text = cache.images[IMAGE].sections[("__TEXT", "__text")]["vm"]
        at, count = text + site, 14 if stub else 16
        before = bytes(cache.read(at, count * 4))
        words = struct.unpack(f"<{count}I", before)
        pc = [at + 4 * n for n in range(count)]
        invoke, descriptor = (isa.address_target(words[n], words[n + 1], pc[n]) for n in (3, 5))
        after = [0x52b80008 if stub else 0x52b84008, STORE_FLAGS,               # mov w8, #0xc0000000（15 是 0xc2000000）
                 isa.adrp(pc[2], invoke, 8), words[4], isa.adrp(pc[4], descriptor, 9), words[6],
                 words[7], words[8], isa.bl(pc[8], isa.branch_target(words[9], pc[9])), words[10]]
        if stub:
            after += [BLOCK_IN_X3, VISIBLE_ONLY, words[12], isa.bl(pc[13], text + stub)]
        else:
            name = selector(cache, METHOD)
            after += [isa.adrp(pc[10], name, 8), isa.add_lo12(name, 1, 8), BLOCK_IN_X3, VISIBLE_ONLY, *words[14:]]
        return ((at, before, struct.pack(f"<{count}I", *after)),)

    def cache_edits(self, ctx, cache):
        return self.edits(ctx, cache) if ctx.t["version"] != "ios15" else ()

    def located_edits(self, ctx, cache):
        return self.edits(ctx, cache)
