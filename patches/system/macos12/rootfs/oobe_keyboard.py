"""屏幕键盘：J81 没有实体键盘，设置助理、登录窗口、锁屏和桌面要输入时用。

osk/ 下的 .m 编成一个程序 refract-osk，三种用法：LoginWindow 会话的 agent（--login）在登录界面显示出来后
淡入输密码的键盘（默认全键盘，可选数字小键盘），Language Chooser 只有浮动圆按钮；Aqua 会话的 agent（--desktop）在设置助理平时只有浮动按钮，
焦点进输入框才弹出键盘，桌面上默认收起，由菜单栏图标或可拖动的浮动圆按钮开关，锁屏界面显示出来后同样淡入输密码的键盘，
熄屏和充电提示期间都不显示（见 osk_visibility.m）；面板置顶、不抢焦点，点键用
CGEventPost 发给前台。LaunchDaemon 以 root 跑 --grant，每次开机在系统 TCC 库给它授权 PostEvent（没有授权
事件被 WindowServer 丢掉；ramdisk 上 TCC 库还没建，只能开机后由 tccd 建好再写），设置完成前守着控制台用户：
设置助理以 _mbsetupuser 登录后 launchd 不按 RunAtLoad 拉起 agent，由它 kickstart。程序在系统卷 /usr/libexec，
并入 TrustCache；plist 写系统卷 /Library，收尾随 firmlink 目录搬进 Data。

Language Chooser 的 +systemHasKeyboard 先看 NVRAM lca_ignore_keyboard / lca_has_keyboard，再数蓝牙 HID
键盘；没有就停在"连接键盘"配对界面。lca_has_keyboard 被内核钩子 hk_nvram_perm 拦成 KernelOnly（防
NVRAM 写满），所以改程序：数键盘那次调用换成返回 1。

MENU_BAR_ALWAYS_VISIBLE：键盘入口在菜单栏，默认让菜单栏常显（不自动隐藏、全屏 App 里也显示）。守护进程和
桌面 agent 带 --menubar，各自经 cfprefsd 写一次默认值（所有用户 /Library/Preferences/.GlobalPreferences.plist、
用户自己的全局域），已有值的不动、只写一次，之后用户的选择一律保留。不直接往层里放 .GlobalPreferences.plist：
收尾搬进 Data 时会盖掉模板里的同名文件。还原：系统偏好设置 → 程序坞与菜单栏，勾上"自动隐藏和显示菜单栏"/"在全屏
幕下自动隐藏和显示菜单栏"；或 defaults delete -g AppleMenuBarVisibleInFullscreen（及 _HIHideMenuBar），
sudo defaults delete /Library/Preferences/.GlobalPreferences 同名两个键，重新登录生效。
"""
import struct
from pathlib import Path

from core.context import REPO
from patches.system.macos12.rootfs import ios_binary, layer

SRC_DIR = Path(REPO) / "patches/system/macos12/rootfs/osk"
MENU_BAR_ALWAYS_VISIBLE = True    # False：不改菜单栏的系统默认值（浮动圆按钮照常可用）
MENUBAR_ARG = "<string>--menubar</string>" if MENU_BAR_ALWAYS_VISIBLE else ""
BINARY = "usr/libexec/refract-osk"
PLIST = ('<?xml version="1.0" encoding="UTF-8"?>\n'
         '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
         '<plist version="1.0"><dict><key>Label</key><string>{label}</string>'
         '<key>ProgramArguments</key><array><string>/' + BINARY + '</string>{args}</array>'
         '<key>RunAtLoad</key><true/>{extra}</dict></plist>\n')
AGENT_EXTRA = ('<key>LimitLoadToSessionType</key><string>{}</string><key>ProcessType</key><string>Interactive</string>'
               '<key>KeepAlive</key><dict><key>SuccessfulExit</key><false/></dict>')
LOGIN_AGENT = ("Library/LaunchAgents/com.refract.osk-login.plist",
               PLIST.format(label="com.refract.osk-login", args="<string>--login</string>",
                            extra=AGENT_EXTRA.format("LoginWindow")))
AGENT = ("Library/LaunchAgents/com.refract.osk.plist",
         PLIST.format(label="com.refract.osk", args="<string>--desktop</string>" + MENUBAR_ARG,
                      extra=AGENT_EXTRA.format("Aqua")))
DAEMON = ("Library/LaunchDaemons/com.refract.osk-grant.plist",
          PLIST.format(label="com.refract.osk-grant", args="<string>--grant</string>" + MENUBAR_ARG, extra=""))


KEYBOARD_COUNT = 0x1000119a0 - 0x100000000       # +systemHasKeyboard：bl _IOBluetoothNumberOfKeyboardHIDDevices
KEYBOARD_OLD, KEYBOARD_NEW = 0x940020A0, 0xD2800020   # → mov x0, #1


def language_chooser(data):
    if struct.unpack_from("<I", data, KEYBOARD_COUNT)[0] != KEYBOARD_OLD:
        raise ValueError("Language Chooser 不是 21G115 版本")
    struct.pack_into("<I", data, KEYBOARD_COUNT, KEYBOARD_NEW)


FIXUPS = {"System/Library/CoreServices/Language Chooser.app/Contents/MacOS/Language Chooser": language_chooser}


@layer.overlay("macos-osk", *sorted(SRC_DIR.glob("*.[mh]")))
def build(ctx, root):
    # 没有 PRE_LOGIN 窗口能显示，但发按键时建事件连接被拒（"not permitted to connect ... before login"）
    binary = layer.compile(sorted(SRC_DIR.glob("*.m")), root / BINARY, "-fobjc-arc", "-lsqlite3", layer.PRE_LOGIN,
                           frameworks=("Cocoa", "Carbon", "Security", "SystemConfiguration", "QuartzCore"))
    for rel, text in (LOGIN_AGENT, AGENT, DAEMON):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
        (root / rel).chmod(0o644)
    return [ios_binary.sign(binary, identifier="com.refract.osk")]


def install(ctx):
    # 留下设备端旧程序，ramdisk 写系统卷时可随时回滚。全新安装时旧程序还不存在，跳过备份，不能让整条命令失败。
    src, bak = f"/mnt6/{BINARY}", f"/mnt6/{BINARY}.refract-backup"
    ctx.ssh.sh(f'if [ -e {src} ] && [ ! -e {bak} ]; then /bin/cp -p {src} {bak}; fi')
    ctx.ssh.deploy_path(str(build(ctx)[0]), "/mnt6", uid=0, gid=0)
