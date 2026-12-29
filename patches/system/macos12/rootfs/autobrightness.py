"""亮度下限与可选的自动亮度：refract-autobrightnessd（autobrightness.m）+ LaunchAgent com.refract.autobrightness。

端口配置开关（ctx.t，写在 ports/ipad5.py 的 macos12 项里）：
- "brightness_floor"（默认 True）：装这个代理做亮度下限（滑块到 0 时 CoreBrightness 会关背光，iPad 没有亮度键，
  黑屏后找不回滑块）。
- "auto_brightness"（默认 False）：代理带 --auto，按环境光自动调亮度。默认不开：上机日志里 WindowServer 的
  commitBrightness 已带 ambient/filtered ambient 读数，system_profiler 也显示"Automatically Adjust Brightness: Yes"，
  CoreBrightness 自己的自动亮度可能已经在工作；两边同时调会抢。开了之后，CoreBrightness 的自动亮度开着时
  代理也会让路（见 autobrightness.m）。没有环境光传感器时 --auto 什么都不做，只剩下限。
两个都关时这一层为空（不装代理）。
"""
import plistlib
from pathlib import Path

from patches.system.macos12.rootfs import ios_binary, layer

SRC = Path(__file__).with_name("autobrightness.m")
DAEMON = "usr/libexec/refract-autobrightnessd"
PLIST = "System/Library/LaunchAgents/com.refract.autobrightness.plist"
FLOOR_SETTING, AUTO_SETTING = "brightness_floor", "auto_brightness"


def enabled(ctx):
    """(装不装代理, 开不开自动亮度)。"""
    auto = bool(ctx.t.get(AUTO_SETTING, False))
    return bool(ctx.t.get(FLOOR_SETTING, True)) or auto, auto


def agent(auto):
    return dict(Label="com.refract.autobrightness",
                ProgramArguments=["/" + DAEMON, *(["--auto"] if auto else [])],
                RunAtLoad=True, KeepAlive={"SuccessfulExit": False}, ThrottleInterval=30,
                ProcessType="Adaptive", LimitLoadToSessionType=["Aqua", "LoginWindow"])


@layer.overlay("macos-autobrightness")
def build(ctx, root):
    install, auto = enabled(ctx)
    if not install:
        return []
    binary = layer.compile(SRC, root / DAEMON, "-fobjc-arc", layer.PRE_LOGIN, frameworks=("AppKit", "CoreGraphics", "IOKit"))
    (root / PLIST).parent.mkdir(parents=True)
    (root / PLIST).write_bytes(plistlib.dumps(agent(auto)))
    return [ios_binary.sign(binary, identifier="com.refract.autobrightness")]


class Autobrightness(layer.Layer):
    id = "rootfs.autobrightness"
    settings = {"brightness_floor": True, "auto_brightness": False}
    note = "refract-autobrightnessd：亮度下限约 4 nits（FloorNits 默认值）；auto_brightness 开时按环境光调亮度（CoreBrightness 自动亮度开着则让路）"

    build = staticmethod(build)

    def report(self, ctx):
        install, auto = enabled(ctx)
        return dict(floor=install, auto=auto)

    def remove(self, ctx):
        return () if enabled(ctx)[0] else (DAEMON, PLIST)
