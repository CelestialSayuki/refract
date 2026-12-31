"""平板用法的几件，源码都在 system/macos12/rootfs，这里按 11.6 重编：屏幕键盘 refract-osk、窗口按钮触摸放大 refract-winbuttons、
实体按键 refract-homed。

电源键短按锁屏并只关屏幕，不睡眠：这台机睡眠后能不能唤醒没验证过，睡死了只能重新连线引导。
键盘按签名里的 com.apple.private.tcc.allow 取得发按键的授权，不装改 TCC 库的 osk-grant。
"""
import plistlib

from patches.device.s5l8960x.macos11.rootfs.common import TARGET
from patches.system.macos12.rootfs import hardware_buttons, ios_binary, layer, oobe_keyboard, winbuttons

KEYBOARD_ENTITLEMENTS = {"com.apple.private.tcc.allow": ["kTCCServicePostEvent", "kTCCServiceAccessibility"]}
AGENTS = "Library/LaunchAgents"
POWER_PREFS = "Library/Preferences/com.refract.powerbutton.plist"


@layer.overlay("tablet")
def build(ctx, root):
    options = (*TARGET, "-fobjc-arc", layer.PRE_LOGIN)
    programs = (
        (sorted(oobe_keyboard.SRC_DIR.glob("*.m")), oobe_keyboard.BINARY, ("-lsqlite3",), "com.refract.osk", KEYBOARD_ENTITLEMENTS,
         ("Cocoa", "Carbon", "Security", "SystemConfiguration", "QuartzCore")),
        (winbuttons.SRC, winbuttons.AGENT_BINARY, (), winbuttons.LABEL, winbuttons.ENTITLEMENTS,
         ("AppKit", "ApplicationServices", "CoreGraphics")),
        (hardware_buttons.SRC, hardware_buttons.DAEMON, (), hardware_buttons.LABEL, hardware_buttons.ENTITLEMENTS,
         ("AppKit", "ApplicationServices", "CoreServices", "CoreGraphics", "IOKit", "CoreAudio")),
    )
    hashes = [ios_binary.sign(layer.compile(source, root / binary, *options, *extra, frameworks=frameworks),
                              plistlib.dumps(rights), identifier=label)
              for source, binary, extra, label, rights, frameworks in programs]
    files = {rel: text.encode() for rel, text in (oobe_keyboard.LOGIN_AGENT, oobe_keyboard.AGENT)}
    files |= {f"{AGENTS}/{module.LABEL}.plist": plistlib.dumps(module.AGENT) for module in (winbuttons, hardware_buttons)}
    files[POWER_PREFS] = plistlib.dumps({"ShortAction": "displayoff"})
    for name, data in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(data)
    return hashes


class Tablet(layer.Layer):
    id = "rootfs.tablet"
    note = "屏幕键盘、窗口按钮触摸放大、实体按键"
    build = staticmethod(build)
