"""亮度下限：refract-autobrightnessd（autobrightness.m）+ LaunchAgent com.refract.autobrightness。

滑块到 0 时 CoreBrightness 会关背光，iPad 没有亮度键，黑屏后找不回滑块，所以低于下限就拉回。
自动亮度用系统自带的（系统偏好设置 → 显示器）。
"""
import plistlib
from pathlib import Path

from patches.system.macos12.rootfs import ios_binary, layer

SRC = Path(__file__).with_name("autobrightness.m")
DAEMON = "usr/libexec/refract-autobrightnessd"
PLIST = "System/Library/LaunchAgents/com.refract.autobrightness.plist"


def agent():
    return dict(Label="com.refract.autobrightness", ProgramArguments=["/" + DAEMON],
                RunAtLoad=True, KeepAlive={"SuccessfulExit": False}, ThrottleInterval=30,
                ProcessType="Adaptive", LimitLoadToSessionType=["Aqua", "LoginWindow"])


@layer.overlay("macos-autobrightness")
def build(ctx, root):
    binary = layer.compile(SRC, root / DAEMON, "-fobjc-arc", layer.PRE_LOGIN, frameworks=("AppKit", "CoreGraphics", "IOKit"))
    (root / PLIST).parent.mkdir(parents=True)
    (root / PLIST).write_bytes(plistlib.dumps(agent()))
    return [ios_binary.sign(binary, identifier="com.refract.autobrightness")]


class Autobrightness(layer.Layer):
    id = "rootfs.autobrightness"
    note = "refract-autobrightnessd：亮度下限约 4 nits（FloorNits 默认值）"

    build = staticmethod(build)
