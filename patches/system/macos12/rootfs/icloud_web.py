"""iCloud 的内嵌网页（条款等）按内容调整窗口大小。

网页自己会量内容、调 window.resizeTo（core.js 的 Setup.windowResize），但苹果服务器按请求头 X-MMe-Client-Info 里的机型
把页面标成 iPad（hw.model 报 iPad5,3，设备列表才显示成 iPad），它就跳过：设置助理里的条款窗口停在“正在载入…”的 179×80，看不到“同意”。
不能改请求头里的机型：条款请求会被回 401，页面打不开，设置助理却当作已同意继续走，最后 iCloud 没设置成（J81 实测）。

改 -[MMWebKitViewController mmWebKitControllerDidFinishLoading:] 里通知 delegate 的那次调用：通知完把页面里的设备标记
改回 Mac，叫它自己调一次；之后翻页也由它自己调。代码是 icloud_web.c。
"""
import struct
import tempfile
from pathlib import Path

from patches.lib.epitaxy import isa
from patches.lib.kernel import kcc
from patches.system.macos12.rootfs import lse_tramp

SOURCE = Path(__file__).with_suffix(".c").read_text(encoding="utf-8")
SITE, SITE_WORD = 0x1A57C1CD8, 0x94017016           # bl objc_msgSend
SYMBOLS = {                                         # 21G115
    "objc_msgSend": 0x1801B2580, "CFStringCreateWithCString": 0x180376FF0, "CFRelease": 0x1803801C0,
    "sel_controller": 0x1CADCCE6C, "sel_view": 0x1CA80AE5B, "sel_evaluate": 0x1CAEAE338,
}
SELECTORS = {"sel_controller": b"webKitController\0", "sel_view": b"webView\0", "sel_evaluate": b"stringByEvaluatingJavaScriptFromString:\0"}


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
        objects = kcc.compile_sources([source], work, cflags=("-ffixed-x18",), fp=True)      # x18 归系统用
    size = len(kcc.link(objects, SITE & ~0xFFF, 0, SYMBOLS)[0])
    zone = min((z for z in lse_tramp.free_zones(cache) if abs(z[0] - SITE) < 100 << 20 and z[1] - z[0] >= size + 0x40),
               key=lambda z: abs(z[0] - SITE))
    base = zone[0] + 0x20
    code, _, labels = kcc.link(objects, base, 0, SYMBOLS)
    f, at = cache.loc(base)
    f[at:at + len(code)] = bytes(code)
    struct.pack_into("<I", site, offset, isa.bl(SITE, labels["finish_loading"]))
    for m in cache.f:
        m.flush()
    return [(cache.paths[cache.f.index(f)], at + i) for i in range(0, len(code), 4)] + [(cache.paths[cache.f.index(site)], offset)]
