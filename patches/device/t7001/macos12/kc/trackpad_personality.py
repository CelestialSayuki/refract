"""妙控板 2（USB）personality 换成 macOS 的多点触控参数（虚拟妙控板见 impl/rootfs/trackpadd.c）。

iOS 的 "Magic Trackpad 2 (USB) - AppleMultitouchTrackpadHIDEventDriver" 带的 DefaultMultitouchProperties 是 iPad 的：
- parser-type 1001 / parser-options 7：macOS MultitouchHID 按 parser-type 选管理器，1001 走
  MTTrackpadEmbeddedHIDManager（iPad 式事件派发），1000 才是 macOS 的 MTTrackpadHIDManager（指针、滚动、手势）；
  macOS 妙控板 2 用 1000 / 39。
- IOCFPlugInTypes 指向 iOS 路径 AppleMultitouchSPI.kext/PlugIns/MultitouchHID.plugin，那里放的是触摸屏代理
  （impl/rootfs/touch_plugin.c），改指 macOS 原生插件。
- ActuationSupported / ForceSupported 保持 iOS 原值 true：妙控板 2 的点按由 MultitouchHID 按压力判定，
  关掉就不出点击；执行器由 trackpadd 另建虚拟设备给 AppleActuatorHIDEventDriver 接。
"""
import re

from core.patch import Patch
from patches.lib.kernel.image import Kernel

PERSONALITY = b"<key>Magic Trackpad 2 (USB) - AppleMultitouchTrackpadHIDEventDriver</key>"
PLUGIN = (b"<string>AppleMultitouchSPI.kext/PlugIns/MultitouchHID.plugin</string>",
          b"<string>AppleMultitouchDriver.kext/Contents/PlugIns/MultitouchHID.plugin</string>")
INTEGERS = {b"parser-type": 1000, b"parser-options": 39}


def _integer(region, key, value):
    pattern = re.compile(rb"<key>" + key + rb"</key><integer[^>]*?(?:/>|>[^<]*</integer>)")
    hits = pattern.findall(region)
    if len(hits) != 1 or b' ID="' in hits[0]:
        raise ValueError(f"{key.decode()} 结构变化：{hits}")
    return pattern.sub(b"<key>" + key + b'</key><integer size="64">' + hex(value).encode() + b"</integer>", region)


class TrackpadPersonality(Patch):
    id = "kc.trackpad_personality"
    layer = "kc"
    feature = "macos"
    requires = ("kc.j81_clean",)
    note = "妙控板 2（USB）personality 用 macOS 的 parser-type 与原生 MultitouchHID 插件（虚拟妙控板）"

    def apply(self, ctx, art):
        kernel = Kernel(art)
        xml = kernel.xml
        if xml.count(PERSONALITY) != 1:
            raise ValueError("妙控板 2 personality 结构变化")
        start = xml.index(PERSONALITY)
        options = xml.index(b"<key>parser-options</key>", start)
        end = xml.index(b">", xml.index(b"<integer", options)) + 1
        if not xml[end - 2:end] == b"/>":
            end = xml.index(b"</integer>", end) + len(b"</integer>")
        region = xml[start:end]
        if region.count(b" - Apple") != 1 or region.count(PLUGIN[0]) != 1:
            raise ValueError("妙控板 2 personality 范围不对")
        region = region.replace(*PLUGIN)
        for key, value in INTEGERS.items():
            region = _integer(region, key, value)
        xml = xml[:start] + region + xml[end:]
        seg = next(s for s in kernel.segs if s["name"] == "__PRELINK_INFO")
        if len(xml) > seg["fs"]:
            raise ValueError("prelink plist 超出段")
        data = bytearray(kernel.data)
        data[seg["fo"]:seg["fo"] + seg["fs"]] = xml.ljust(seg["fs"], b"\0")
        out = ctx.wk("kc.trackpad-personality.raw")
        with open(out, "wb") as f:
            f.write(data)
        return out
