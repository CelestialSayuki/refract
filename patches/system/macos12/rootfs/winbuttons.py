"""窗口按钮触摸放大：refract-winbuttons（winbuttons.m）+ LaunchAgent com.refract.winbuttons（Aqua 会话）。

代理用辅助功能 API 取前台窗口三个标准按钮（关闭、最小化、缩放）的外接矩形，按 Darwin 通知 com.refract.winbuttons
发布（格式同屏幕键盘区域，见 winbuttons.m 文件头），WindowServer 里的触摸插件（touch_plugin.c）把附近的点按吸到
按钮上。按钮外观不变，只是触摸目标变大。

授权：辅助功能（kTCCServiceAccessibility）。程序并入 TrustCache（平台二进制），签名带
com.apple.private.tcc.allow，tccd 直接放行（同 ipados.TRACKPAD_ENTITLEMENTS 的 kTCCServiceListenEvent），
不必像 refract-osk 那样开机由 root 守护进程写 TCC 库。

端口配置开关（ctx.t，写在 ports/ipad5.py 的 macos12 项里）："window_button_targets"（默认 True）。关掉时这一层为空，
安装时删掉旧的代理；运行时另有偏好 com.refract.winbuttons Enabled（默认 YES），见 winbuttons.m。
"""
import plistlib
from pathlib import Path

from patches.system.macos12.rootfs import ios_binary, layer

SRC = Path(__file__).with_name("winbuttons.m")
AGENT_BINARY = "usr/libexec/refract-winbuttons"
PLIST = "System/Library/LaunchAgents/com.refract.winbuttons.plist"
LABEL = "com.refract.winbuttons"
SETTING = "window_button_targets"
# 辅助功能授权：平台二进制带这个 entitlement，tccd 对 AXIsProcessTrusted 和目标应用的 AX 客户端检查都直接放行
ENTITLEMENTS = {"com.apple.private.tcc.allow": ["kTCCServiceAccessibility"]}
# 只在 Aqua 会话：登录窗口没有可用的标准窗口按钮。正常退出（Enabled = NO）不再拉起，崩溃时 10 秒后重来
AGENT = dict(Label=LABEL, ProgramArguments=["/" + AGENT_BINARY], RunAtLoad=True, KeepAlive={"SuccessfulExit": False},
             ThrottleInterval=10, ProcessType="Adaptive", LimitLoadToSessionType=["Aqua"])


def enabled(ctx):
    return bool(ctx.t.get(SETTING, True))


@layer.overlay("macos-winbuttons")
def build(ctx, root):
    if not enabled(ctx):
        return []
    binary = layer.compile(SRC, root / AGENT_BINARY, "-fobjc-arc", frameworks=("AppKit", "ApplicationServices", "CoreGraphics"))
    (root / PLIST).parent.mkdir(parents=True)
    (root / PLIST).write_bytes(plistlib.dumps(AGENT))
    return [ios_binary.sign(binary, plistlib.dumps(ENTITLEMENTS), identifier=LABEL)]


class WindowButtons(layer.Layer):
    id = "rootfs.winbuttons"
    settings = {"window_button_targets": True}
    note = "refract-winbuttons：发布前台窗口三个标准按钮的位置（com.refract.winbuttons），触摸插件把附近的点按吸上去"

    build = staticmethod(build)

    def report(self, ctx):
        return dict(installed=enabled(ctx))

    def remove(self, ctx):
        return () if enabled(ctx) else (AGENT_BINARY, PLIST)
