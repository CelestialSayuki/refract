"""内存不足时先杀谁：以 macOS 自带的 com.apple.jetsamproperties.Mac.plist 为底，抬高显示、输入、登录等关键进程的档位。

内核是 iPadOS 的，可用页低于水位线就按档位从低到高杀进程；Mac 的内核没有这一套，它的表把多数守护进程放在比 App 低的档位也无所谓，
搬过来就成了 WindowServer、opendirectoryd 先被杀，整机黑屏或卡在登录。macOS 12 改的是内核（kc.macos_memory），这个内核上没有那份补丁，改表。

  - 档位 0–21（内核 xnu-7195）：0 空闲、3 后台、10 前台、18 默认、19 关键。只抬不降；
  - 没写上限的进程落到系统级上限（1 GB），一超就杀。NONFATAL 里的另写一个软上限：超了只记一笔，内存紧张时才先杀，launchd 再拉起；
  - 系统偏好设置的面板和各种 ViewService 画在别的程序窗口里，自带 15 MB 上限、档位 0，一打开就超：抬到和 App 相同；
  - Finder 的 Label 是 com.apple.Finder，自带的表写的是小写，两个键都写。
"""
import copy
import plistlib
from pathlib import Path

from patches.system.macos12.rootfs import layer

LAUNCH_DAEMONS = "System/Library/LaunchDaemons"

# (类别, Label) → 目标档位（0–21）。同一 Label 在底表里出现在别的类别时，以底表所在类别为准（见 _categories）。
CRITICAL = 19          # 唯一的显示与输入、硬件看门狗：没有它们设备就不能用（或会被复位）
SYSTEM = 18            # 登录、鉴权、偏好、通知、launchd 事件源等，挂了会连带一串进程失败
ACCESSORY = 12         # 音频、蓝牙（蓝牙键盘）、Wi-Fi、传感器：比前台 App 高一档
SHELL = 11             # Dock、菜单栏、控制中心、Finder：可重启，但应晚于 App 被杀
TABLE = {
    ("Daemon", "com.apple.WindowServer"): CRITICAL,
    ("Daemon", "com.apple.hidd"): CRITICAL,
    ("Daemon", "com.refract.osk"): CRITICAL,            # 屏幕键盘，桌面（LaunchAgent，没有实体键盘时唯一的文字输入）
    ("Daemon", "com.refract.osk-login"): CRITICAL,
    ("Daemon", "com.apple.watchdogd"): CRITICAL,
    ("App", "com.apple.loginwindow"): SYSTEM,
    ("Daemon", "com.apple.configd"): SYSTEM,
    ("Daemon", "com.apple.logd"): SYSTEM,
    ("Daemon", "com.apple.runningboardd"): SYSTEM,
    ("Daemon", "com.apple.coreservicesd"): SYSTEM,
    ("Daemon", "com.apple.opendirectoryd"): SYSTEM,
    ("Daemon", "com.apple.securityd"): SYSTEM,
    ("Daemon", "com.apple.UserEventAgent-System"): SYSTEM,
    ("Daemon", "com.apple.diskarbitrationd"): SYSTEM,
    ("Daemon", "com.apple.fseventsd"): SYSTEM,
    ("Daemon", "com.apple.powerd"): SYSTEM,
    ("Daemon", "com.apple.mobile.keybagd"): SYSTEM,
    ("Daemon", "com.apple.cfprefsd.xpc.daemon"): SYSTEM,
    ("Daemon", "com.apple.distnoted.xpc.daemon"): SYSTEM,
    ("Daemon", "com.apple.trustd"): SYSTEM,
    ("Daemon", "com.apple.tccd.system"): SYSTEM,
    ("Daemon", "com.apple.sandboxd"): SYSTEM,
    ("Daemon", "com.refract.sshd"): SYSTEM,
    ("Daemon", "com.apple.audio.coreaudiod"): ACCESSORY,
    ("Daemon", "com.apple.bluetoothd"): ACCESSORY,
    ("Daemon", "com.apple.airportd"): ACCESSORY,
    ("Daemon", "com.apple.mDNSResponder"): ACCESSORY,
    ("Daemon", "com.refract.homed"): ACCESSORY,
    ("Daemon", "com.refract.winbuttons"): ACCESSORY,
    ("App", "com.apple.Dock.agent"): SHELL,
    ("App", "com.apple.SystemUIServer.agent"): SHELL,
    ("App", "com.apple.controlcenter"): SHELL,
    ("App", "com.apple.notificationcenterui.agent"): SHELL,
    ("App", "com.apple.finder"): SHELL,                 # 底表里的键（= Finder 的 CFBundleIdentifier）
    ("App", "com.apple.Finder"): SHELL,
}
# 新建条目时照抄同一类别里另一条的内容（上限等），再改档位
ALIASES = {"com.apple.Finder": "com.apple.finder"}

# 不写上限就按系统级上限（1 GB）一超就杀；这几个被杀等于整个会话没了，改成软上限
RELAXED_LIMIT_MB = 1536
NONFATAL = (
    ("Daemon", "com.apple.WindowServer"),
    ("Daemon", "com.apple.hidd"),
    ("Daemon", "com.refract.osk"),
    ("Daemon", "com.refract.osk-login"),
    ("Daemon", "com.apple.watchdogd"),
    ("App", "com.apple.loginwindow"),
)
PANE_SUFFIXES = (".remoteservice", "ViewService", "RemoteService")
PANE_LABELS = ("com.apple.systempreferences.legacyLoader.arm64",)
PANE_LIMIT_MB = 300           # = 表里 com.apple.systempreferences 的软上限
PANE_PRIORITY = 1             # = App 类别的 Global
SOFT_HARD = (("ActiveSoftMemoryLimit", "ActiveHardMemoryLimit"),
             ("InactiveSoftMemoryLimit", "InactiveHardMemoryLimit"))


def _categories(table, label):
    """底表里出现了这个 Label 的类别名。"""
    return [name for name, category in table["Version4"].items()
            if isinstance(category, dict) and label in category.get("Override", {})]


def _where(table, default_category, label):
    """要写的类别：底表里有这个 Label 就用它所在的类别，否则看别名所在的类别，都没有用默认类别。"""
    return _categories(table, label) or _categories(table, ALIASES.get(label)) or [default_category]


def _override(table, name):
    category = table["Version4"].setdefault(name, {"Default": {"Global": {}}, "Override": {"Global": {}}})
    return category.setdefault("Override", {})


def _entry(override, label):
    if label not in override and ALIASES.get(label) in override:
        override[label] = copy.deepcopy(override[ALIASES[label]])
    return override.setdefault(label, {})


def _positive(value):
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _relax(entry, mb):
    """Active、Inactive 各写一个至少 mb 的软上限，去掉 Hard（一超就杀）。"""
    for soft, hard in SOFT_HARD:
        entry[soft] = max([mb, *(v for v in (entry.get(soft), entry.pop(hard, None)) if _positive(v))])


def _panes(table):
    """界面服务的 (类别, Label)。"""
    override = table["Version4"].get("XPCService", {}).get("Override", {})
    return [("XPCService", label) for label in override
            if label.endswith(PANE_SUFFIXES) or label in PANE_LABELS]


def compose(base):
    """base：macOS 自带的表 → 新表。"""
    out = copy.deepcopy(base)
    panes = _panes(out)
    for (default_category, label), wanted in [*TABLE.items(), *((pane, PANE_PRIORITY) for pane in panes)]:
        for name in _where(out, default_category, label):
            override = _override(out, name)
            floor = override.get("Global", {}).get("JetsamPriority", 0)
            entry = _entry(override, label)
            entry["JetsamPriority"] = max(wanted, entry.get("JetsamPriority", floor))
    for (default_category, label), mb in [*((key, RELAXED_LIMIT_MB) for key in NONFATAL), *((pane, PANE_LIMIT_MB) for pane in panes)]:
        for name in _where(out, default_category, label):
            _relax(_entry(_override(out, name), label), mb)
    return out


@layer.overlay("jetsam")
def build(ctx, root):
    mac = Path(ctx.mount_userland())
    (table,) = (mac / LAUNCH_DAEMONS).glob("com.apple.jetsamproperties.*.plist")     # 有两份时 launchd 报错，只改原有那一份
    output = root / LAUNCH_DAEMONS / table.name
    output.parent.mkdir(parents=True)
    output.write_bytes(plistlib.dumps(compose(plistlib.loads(table.read_bytes()))))
    return []


class Jetsam(layer.Layer):
    id = "rootfs.jetsam"
    note = "内存不足时后台 App 先走，显示、输入、登录相关的进程留到最后"
    build = staticmethod(build)
