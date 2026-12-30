"""删掉自带 App 后，“储存空间”里它的数据显示成包名（如 com.apple.VoiceMemos）。

+[PSUsageBundleApp usageBundleAppForBundleWithIdentifier:withTotalSize:andCategories:] 只查已装的 App，查不到就拿包名当名字。
删掉的自带 App 在 /System/Library/AppPlaceholders 里还有占位包，名字都在：查不到时再查一次占位包，还没有才用包名。
原代码又取了一遍手上就有的包名，省下来的位置正好够用。

16 自己会查占位包、拿到正确的名字，却又被插件报上来的包名盖掉（StorageData 的 _getOrCreateApp）：插件报的名字就是包名时不盖。
原代码取了两遍插件的名字，省一遍正好够判断。
"""
import struct

from core.overlay import SourceOverlay
from patches.lib.epitaxy import isa

IMAGE = "/System/Library/PrivateFrameworks/Preferences.framework/Preferences"
MOV_X2_X19, MOV_X22_X0, MOV_X0_X22, MOV_X1_X23 = 0xaa1303e2, 0xaa0003f6, 0xaa1603e0, 0xaa1703e1
SAVE_CLASS, LOAD_CLASS, CLEAR_X23 = 0x9e6702a8, 0x9e660100, 0xd2800017          # fmov d8, x21；fmov x0, d8；mov x23, #0


def lookup(words, at, selector):
    """words：从取 LSApplicationProxy 类到 cbnz x21（有名字就跳走）的 28 条指令。没有列出来的都是原指令。"""
    done = isa.branch_target(words[27], at + 27 * 4)
    pc = [at + 4 * n for n in range(28)]
    new = list(words)
    new[2:4] = isa.adrp(pc[2], selector, 23), isa.add_lo12(selector, 23)            # x23 = 第二次要用的方法
    new[4:6] = SAVE_CLASS, isa.b(pc[5], pc[9])
    new[6:9] = CLEAR_X23, LOAD_CLASS, isa.b(pc[8], pc[12])      # 第二次从这里进，x1 已经是新方法
    new[12] = MOV_X2_X19
    new[16] = MOV_X22_X0
    new[23] = MOV_X0_X22
    new[25:28] = isa.cbz(pc[25], done, 21, nonzero=True), MOV_X1_X23, isa.cbz(pc[27], pc[6], 1, nonzero=True)
    return new


def selector(cache, name):
    """选择子统一后的那份字符串的地址：不在任何库的节里（库里自带的那份不算）。"""
    for m in cache.cache.mappings:
        if m.init_prot & 2 or not m.address:
            continue
        data, at, end = cache.cache._files[m.path].data, m.file_offset, m.file_offset + m.size
        while (at := data.find(b"\0" + name + b"\0", at, end)) >= 0:
            at += 1
            if cache.section_at(m.address + at - m.file_offset) is None:
                return m.address + at - m.file_offset
    raise ValueError(f"缓存里没有选择子 {name.decode()}")


# 16：StorageData 的 __text 内偏移；IS_EQUAL 是 objc_msgSend$isEqualToString:
STORAGE = "/System/Library/PrivateFrameworks/StorageData.framework/StorageData"
AT, SET, RELEASE, KEEP, IS_EQUAL = 0x4c3c, 0x4c58, 0x4c64, 0x4c68, 0x24ccc
KEEP_NAME = (isa.cbz(AT, KEEP, 0), 0xaa0003fb, 0xaa1603e2,              # 没有名字就不改；mov x27, x0；mov x2, x22（包名）
             isa.bl(AT + 12, IS_EQUAL), isa.cbz(AT + 16, SET, 0, x=False), isa.b(AT + 20, RELEASE))
# 13～15：28 条指令的开头，相对 Preferences 的 __text
SITES = {"ios13": 0xc1f14, "ios14": 0xcc0a8, "ios15": 0xce1d0}


class StorageAppName(SourceOverlay):
    id = "apple.storage_app_name"
    versions = (*SITES, "ios16")
    note = "删掉的自带 App 在“储存空间”里显示名字，不显示包名"

    def cache_edits(self, ctx, cache):
        if ctx.t["version"] != "ios16":
            return ()
        at = cache.images[STORAGE].sections[("__TEXT", "__text")]["vm"] + AT
        return ((at, bytes(cache.read(at, 24)), struct.pack("<6I", *KEEP_NAME)),)

    def located_edits(self, ctx, cache):
        at = cache.images[IMAGE].sections[("__TEXT", "__text")]["vm"] + SITES[ctx.t["version"]]
        before = bytes(cache.read(at, 28 * 4))
        after = lookup(struct.unpack("<28I", before), at, selector(cache, b"applicationProxyForSystemPlaceholder:"))
        return ((at, before, struct.pack("<28I", *after)),)
