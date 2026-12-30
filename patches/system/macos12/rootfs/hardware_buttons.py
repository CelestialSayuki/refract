"""Home 键与电源键：refract-homed（homed.m）+ LaunchAgent com.refract.homed。

按键链路（内核 iPadOS 15.8.8 的 kc 里核对过）：AppleM68Buttons 驱动设备树 /buttons（compatible "buttons"，
button-names = hold、menu、voldown、volup、halleffect…），按下、松开各发一笔 IOHIDEvent 键盘事件：
hold（电源键）= 0x0C/0x30，menu（Home 键）= 0x0C/0x40，音量 = 0x0C/0xE9、0xEA。macOS 的 HID 事件系统（WindowServer）
照常收到，但 Menu 在 macOS 上没有动作，Power 上机也不睡眠。代理以监听方式（不拦截）收这两个键，自己做动作：
Home 单击显示桌面、双击调度中心、长按启动台（只在桌面）；电源键短按锁屏并睡眠、长按弹关机对话框（登录窗口、锁屏也管）。

端口配置开关（ctx.t，写在 ports/ipad5.py 的 macos12 项里）："hardware_buttons"（默认 True）。关掉时这一层为空，
补丁会删掉之前装过的代理。运行时开关在偏好域 com.refract.homebutton / com.refract.powerbutton（见 homed.m 文件头）。

授权（平台二进制，进信任缓存）：
- com.apple.private.hid.client.event-monitor：以监听类型连 HID 事件系统（WindowServer 自己也带这一条）；
- com.apple.private.tcc.allow：kTCCServiceListenEvent（"输入监控"：收键盘类事件）、kTCCServicePostEvent（Dock 接口
  不可用时发快捷键的后备）、kTCCServiceAppleEvents（给 loginwindow 发关机对话框/睡眠的苹果事件），免弹窗放行，
  同 ipados.TRACKPAD_ENTITLEMENTS 的做法；kTCCServiceAccessibility 给“关掉最后一个窗口就退出应用”用（quitlast.m，默认关：
  defaults write com.refract.quitlast Enabled -bool YES; notifyutil -p com.refract.quitlast.config）。
"""
import plistlib
from pathlib import Path

from patches.system.macos12.rootfs import ios_binary, layer

SRC = [Path(__file__).with_name(name) for name in ("homed.m", "quitlast.m")]
DAEMON = "usr/libexec/refract-homed"
PLIST = "System/Library/LaunchAgents/com.refract.homed.plist"
LABEL = "com.refract.homed"
SETTING = "hardware_buttons"
ENTITLEMENTS = {
    "com.apple.private.hid.client.event-monitor": True,
    "com.apple.private.tcc.allow": ["kTCCServiceListenEvent", "kTCCServicePostEvent", "kTCCServiceAppleEvents",
                                      "kTCCServiceAccessibility"],
}
# LoginWindow 与 Aqua 会话各一个（电源键在登录窗口也要管）；只在控制台上的那个会话动作（homed.m 的 session_state）。
# Interactive：按键响应不受后台节流；没有按键时阻塞在运行循环上，不占 CPU。
# 退出码 0（不是 iPad 按键驱动）不再拉起；非零（WindowServer、HID 事件系统还没就绪）隔 ThrottleInterval 重来。
AGENT = dict(Label=LABEL, ProgramArguments=["/" + DAEMON], RunAtLoad=True, KeepAlive={"SuccessfulExit": False},
             ThrottleInterval=10, ProcessType="Interactive", LimitLoadToSessionType=["Aqua", "LoginWindow"])


def enabled(ctx):
    return bool(ctx.t.get(SETTING, True))


@layer.overlay("macos-homed")
def build(ctx, root):
    if not enabled(ctx):
        return []
    binary = layer.compile(SRC, root / DAEMON, "-fobjc-arc", layer.PRE_LOGIN, frameworks=("AppKit", "ApplicationServices", "CoreServices", "CoreGraphics", "IOKit"))
    (root / PLIST).parent.mkdir(parents=True)
    (root / PLIST).write_bytes(plistlib.dumps(AGENT))
    return [ios_binary.sign(binary, plistlib.dumps(ENTITLEMENTS), identifier=LABEL)]


class HardwareButtons(layer.Layer):
    id = "rootfs.hardware_buttons"
    settings = {"hardware_buttons": True}
    note = "refract-homed：旁听 AppleM68Buttons 的 Home（0x0C/0x40）与电源键（0x0C/0x30），不拦截事件"

    build = staticmethod(build)

    def report(self, ctx):
        return dict(installed=enabled(ctx))

    def remove(self, ctx):
        return () if enabled(ctx) else (DAEMON, PLIST)
