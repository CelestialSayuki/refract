"""iCloud 的内嵌网页（条款、家人共享、储存空间等）按电脑版显示。

苹果服务器按请求头 X-MMe-Client-Info 里的机型决定网页版式。hw.model 报 iPad5,3（设备列表才显示成 iPad），网页就当自己
在 iPad 上全屏显示，不调 window.resizeTo：设置助理里的条款窗口停在“正在载入…”的 179×80，看不到“同意”。
这里只在 AOSUI 打开网页时把机型换成板号（J81AP，和 akd 登录时报的一样），别的请求不变。

改 -[MMWebKitController loadURLRequest:] 里 setLoadingRequest: 那次调用，请求此时已是可改的副本；代码是 icloud_web.c。
"""
import struct
import tempfile
from pathlib import Path

from patches.lib.epitaxy import isa
from patches.lib.kernel import kcc
from patches.system.macos12.rootfs import lse_tramp

SOURCE = Path(__file__).with_suffix(".c").read_text(encoding="utf-8")
SITE, SITE_WORD = 0x1A57EAB4C, 0x9400CC79           # bl objc_msgSend
SYMBOLS = {                                         # 21G115
    "objc_msgSend": 0x1801B2580, "sysctlbyname": 0x1801F22DC, "CFStringCreateWithCString": 0x180376FF0, "CFRelease": 0x1803801C0,
    "client_info_key": 0x1DB2EB620,                 # AppleAccount 里的 @"X-MMe-Client-Info"
    "sel_value": 0x1CA83B6B3, "sel_set_value": 0x1CA81F5B8, "sel_replace": 0x1CA67AACC,
}
SELECTORS = {"sel_value": b"valueForHTTPHeaderField:\0", "sel_set_value": b"setValue:forHTTPHeaderField:\0",
             "sel_replace": b"stringByReplacingOccurrencesOfString:withString:\0"}


def apply(paths):
    cache = lse_tramp.Cache(paths, write=True)
    site, offset = cache.loc(SITE)
    if struct.unpack_from("<I", site, offset)[0] != SITE_WORD:
        raise ValueError(f"{SITE:#x} 原指令不符（缓存版本不对）")
    for name, text in SELECTORS.items():
        f, at = cache.loc(SYMBOLS[name])
        if f[at:at + len(text)] != text:
            raise ValueError(f"{SYMBOLS[name]:#x} 处不是 {text[:-1].decode()}")
    with tempfile.TemporaryDirectory() as work:
        source = Path(work, "icloud_web.c")
        source.write_text(SOURCE, encoding="utf-8")
        objects = kcc.compile_sources([source], work, cflags=("-ffixed-x18",))      # x18 归系统用
    size = len(kcc.link(objects, SITE & ~0xFFF, 0, SYMBOLS)[0])
    zone = min((z for z in lse_tramp.free_zones(cache) if abs(z[0] - SITE) < 100 << 20 and z[1] - z[0] >= size + 0x40),
               key=lambda z: abs(z[0] - SITE))
    base = zone[0] + 0x20
    code, _, labels = kcc.link(objects, base, 0, SYMBOLS)
    f, at = cache.loc(base)
    f[at:at + len(code)] = bytes(code)
    struct.pack_into("<I", site, offset, isa.bl(SITE, labels["set_loading_request"]))
    for m in cache.f:
        m.flush()
    return [(cache.paths[cache.f.index(f)], at + i) for i in range(0, len(code), 4)] + [(cache.paths[cache.f.index(site)], offset)]
