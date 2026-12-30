"""J81（2 GB）上 macOS 12 用户态的 jetsam 表：以 macOS 自带的 com.apple.jetsamproperties.<机型>.plist 为底，
只抬高显示、输入、登录、launchd 关键守护进程的 jetsam 档位，让内存紧张时先杀后台 App 与普通守护进程；
另给最关键的几个进程写非致命的单进程内存上限（见下面"内存上限"）。

为什么要改：内核是 iPadOS 15.8.8 的（CONFIG_JETSAM），可用页低于水位线时按档位从低到高杀进程；Mac 的内核
没有这套按档位主动杀的机制（只有空闲退出和压缩器满时杀最大的），所以 macOS 的表把多数守护进程放在比 App
低的档位也无所谓。搬到 iOS 内核上就成了：WindowServer、hidd、opendirectoryd 这类进程和普通 App 同档甚至更低，
2 GB 内存一紧张就可能先被杀，整机黑屏或卡在登录。

launchd（macOS 12，/sbin/launchd 的字符串）怎么用这张表：
- 开机读 /System/Library/LaunchDaemons/com.apple.jetsamproperties.<机型>.plist（或 .NonUI.plist），
  **同时有两份会报 "found multiple jetsam properties plists!"**：所以只改原有那一份，不另放一份 J81 的；
- Version4 下按类别（Daemon、App、XPCService…）的 Override 里按 Label 查，查不到用该类别的 Global；
  LaunchAgent 也属于 Daemon 类（Mac 表里 com.apple.UserEventAgent-Aqua 就在 Daemon 下），Dock、loginwindow 在 App 下；
- 任务 plist 里也可以直接写 JetsamProperties 字典（JetsamPriority/JetsamMemoryLimit 两个旧键已忽略）；
- `launchctl print system/<label>` 会打印 "jetsam priority = N"、"jetsamproperties category = …"，用来上机核对。

档位刻度：内核是 xnu-8020（iOS 15 / macOS 12 同代），0–21：
  0 空闲 · 3 后台 · 8 UI 辅助 · 10 前台 · 12 音频与外设 · 16 Home · 18 默认（launchd 外起的进程）· 19 关键 · 21 最高。
macOS 13 / iOS 16 起表里改成 0–210；底表若出现 >21 的值，整表按 ÷10 折回 0–21（这里的内核只认 0–21，
否则 >21 的值会被内核夹到最高档，等于全部不可杀）。

改法只"抬不降"：目标档位低于底表（或类别 Global）已有值时保留底表值。

内存上限：表项里的键是 Active/Inactive × Soft/Hard MemoryLimit（MB；macOS 12 的 /sbin/launchd 里就是这四个字符串，
`launchctl print` 打印成 "jetsam memory limit (active, soft) = N MB"）。Soft = 非致命：超了只发一次 EXC_RESOURCE，
进程照常跑，但 iOS 内核在内存紧张时会先杀超了自己上限的进程（highwater，不看档位），launchd 再拉起；
Hard = 致命：一超就被杀。
没写上限或写 -1 的进程落到 boot-args 的 max_task_pmem（systems/macos12.py，1024 MB），而这个系统级上限
**永远是致命的**（xnu memorystatus_update：memlimit <= 0 时改用系统级上限并强制 is_fatal，传进来的非致命标志被忽略）。
macOS 自带的表里 WindowServer、watchdogd 写的是 -1（Mac 内核上等于不限；在构建机 macOS 的表里核对过，12.6 的表
没解出来，上机用 launchctl print 核对），搬到这里就成了"超过 1 GB 立即被杀"，WindowServer 被杀就是整个会话注销。
所以 NONFATAL 里的关键进程另写一个 RELAXED_LIMIT_MB 的软上限（Active、Inactive 都写，去掉同一项里的 Hard 键；
底表已有更大的正值时保留），其余进程的上限一律沿用底表（失控的普通进程照样在 1 GB 处被杀）。
条目里显式写的上限优先于类别 Global（macOS 自带的表就是这样用的：Daemon 的 Global 写了 InactiveHardMemoryLimit -1，
hidd、configd 等再在自己条目里写 InactiveSoftMemoryLimit）。

系统设置的面板（*.remoteservice）和各种 ViewService 是单独的 XPC 服务，把画面嵌进主程序的窗口。macOS 的表给它们 15 MB
软上限、档位 0（比 App 还低）；Mac 不按上限杀进程，搬到这里一打开就超限，内存一紧张最先被杀，面板变成一片白
（上机：“桌面与屏幕保护程序”用到 160 MB，JetsamEvent 里 reason=highwater）。它们属于正在看的窗口，上限提到与系统设置
主程序相同（PANE_LIMIT_MB）、档位提到与 App 相同（PANE_PRIORITY）。

Finder：LaunchAgent 的 Label 是 com.apple.Finder，plist 里另有 CFBundleIdentifier com.apple.finder；macOS 自带的表
用的是小写的 com.apple.finder（App 类别，带 1600 MB 软上限）。launchd 按哪个查没有确认，两个键都写、内容相同
（大写的那条照抄小写那条的上限，见 ALIASES），按哪个查结果都一样。

结果写回原来那一份的位置；输入是原表或本函数的输出都得到同一结果，可重复执行。
"""
import copy
import plistlib
from pathlib import Path

from core import log
from patches.lib.model import hw
from patches.system.macos12.rootfs import layer

LAUNCH_DAEMONS = "System/Library/LaunchDaemons"
PREFIX = "com.apple.jetsamproperties."
MAX_PRIORITY = 21                     # iOS 15 内核（xnu-8020）JETSAM_PRIORITY_MAX

# (类别, Label) → 目标档位（0–21）。同一 Label 在底表里出现在别的类别时，以底表所在类别为准（见 _categories）。
CRITICAL = 19          # 唯一的显示与输入、硬件看门狗：没有它们设备就不能用（或会被复位）
SYSTEM = 18            # 登录、鉴权、偏好、通知、launchd 事件源等，挂了会连带一串进程失败
ACCESSORY = 12         # 音频、蓝牙（蓝牙键盘）、Wi-Fi、传感器：比前台 App 高一档
SHELL = 11             # Dock、菜单栏、控制中心、Finder：可重启，但应晚于 App 被杀
TABLE = {
    ("Daemon", "com.apple.WindowServer"): CRITICAL,
    ("Daemon", "com.apple.hidd"): CRITICAL,
    ("Daemon", "com.refract.trackpadd"): CRITICAL,      # 触摸 → 指针（ipados.TRACKPAD_PLIST）
    ("Daemon", "com.refract.osk"): CRITICAL,            # 屏幕键盘，桌面（LaunchAgent，没有实体键盘时唯一的文字输入）
    ("Daemon", "com.refract.osk-login"): CRITICAL,      # 屏幕键盘，登录窗口会话（oobe_keyboard.LOGIN_AGENT）
    ("Daemon", "com.apple.watchdogd"): CRITICAL,        # 喂硬件看门狗（不带 wdt=-1）：被杀就会看门狗复位
    ("App", "com.apple.loginwindow"): SYSTEM,
    ("Daemon", "com.refract.osk-grant"): SYSTEM,         # 给屏幕键盘授权 PostEvent、设置助理期间拉起键盘（oobe_keyboard.DAEMON）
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
    ("Daemon", "com.apple.kernelmanagerd"): SYSTEM,
    ("Daemon", "com.apple.driverkitd"): SYSTEM,          # iPadOS 搬来的，放行 IOKit 延迟匹配（ipados.DRIVERKIT_DAEMON）
    ("Daemon", "com.apple.mobile.keybagd"): SYSTEM,
    ("Daemon", "com.apple.cfprefsd.xpc.daemon"): SYSTEM,
    ("Daemon", "com.apple.distnoted.xpc.daemon"): SYSTEM,
    ("Daemon", "com.apple.trustd"): SYSTEM,
    ("Daemon", "com.apple.tccd.system"): SYSTEM,
    ("Daemon", "com.apple.sandboxd"): SYSTEM,
    # 下面几个在 Mac 上从不被杀（plist 里没有 EnablePressuredExit），状态只在内存里，重启后拿不回来：launchservicesd 记着
    # 哪个 App 在最前面，被杀后菜单栏整条消失，要注销才恢复（上机）；pboard 是剪贴板；都只有几 MB
    ("Daemon", "com.apple.coreservices.launchservicesd"): SYSTEM,
    ("Daemon", "com.apple.notifyd"): SYSTEM,
    ("Daemon", "com.apple.distnoted.xpc.agent"): SYSTEM,
    ("Daemon", "com.apple.lsd"): SYSTEM,
    ("Daemon", "com.apple.pboard"): SYSTEM,
    ("Daemon", "com.apple.UserEventAgent-Aqua"): SYSTEM,
    ("Daemon", "com.refract.sshd"): SYSTEM,              # 救援入口（firstboot.SSHD_PLIST）
    ("Daemon", "com.refract.console"): SYSTEM,           # 串口 root shell（firstboot.CONSOLE）
    ("Daemon", "com.apple.audio.coreaudiod"): ACCESSORY,
    ("Daemon", "com.apple.bluetoothd"): ACCESSORY,
    ("Daemon", "com.apple.airportd"): ACCESSORY,
    ("Daemon", "com.apple.mDNSResponder"): ACCESSORY,
    ("Daemon", "com.apple.oscard"): ACCESSORY,           # 加速度计（自动旋转）
    ("Daemon", "com.refract.rotate"): ACCESSORY,
    ("Daemon", "com.refract.autobrightness"): ACCESSORY,
    ("Daemon", "com.refract.homed"): ACCESSORY,         # Home 键 / 电源键（hardware_buttons.py）
    ("Daemon", "com.refract.winbuttons"): ACCESSORY,    # 窗口按钮触摸放大（winbuttons.py）
    ("App", "com.apple.Dock.agent"): SHELL,
    ("App", "com.apple.SystemUIServer.agent"): SHELL,
    ("App", "com.apple.controlcenter"): SHELL,
    ("App", "com.apple.notificationcenterui.agent"): SHELL,
    ("App", "com.apple.finder"): SHELL,                 # 底表里的键（= Finder 的 CFBundleIdentifier）
    ("App", "com.apple.Finder"): SHELL,                 # LaunchAgent 的 Label（见文件头"Finder"）
}
# 新建条目时照抄同一类别里另一条的内容（上限等），再改档位
ALIASES = {"com.apple.Finder": "com.apple.finder"}

# 关键进程的非致命上限（见文件头"内存上限"）。2 GB 机型上一个进程到 1.5 GB 已经是失控，非致命只是不让它在
# 1 GB 处一刀毙命、拖着整个会话一起走；内存紧张时它仍会作为 highwater 被杀并由 launchd 拉起。
RELAXED_LIMIT_MB = 1536
NONFATAL = (
    ("Daemon", "com.apple.WindowServer"),
    ("Daemon", "com.apple.hidd"),
    ("Daemon", "com.refract.trackpadd"),
    ("Daemon", "com.refract.osk"),
    ("Daemon", "com.refract.osk-login"),
    ("Daemon", "com.apple.watchdogd"),
    ("App", "com.apple.loginwindow"),
)
# 嵌在别的程序窗口里的界面服务（见文件头“系统设置的面板”）：只改 XPCService 类别里已有的条目
PANE_SUFFIXES = (".remoteservice", "ViewService", "RemoteService")
PANE_LABELS = ("com.apple.systempreferences.legacyLoader.arm64",)
PANE_LIMIT_MB = 300           # = 表里 com.apple.systempreferences 的软上限
PANE_PRIORITY = 1             # = App 类别的 Global
# Safari 的网页进程和图形进程：底表给 1000 / 200 MB 软上限，Mac 上只是记一笔，这里内存一紧张就按 highwater 先杀它们，
# 正在看的视频页会自己重新载入（上机：YouTube 1080p60 连放十来分钟，网页进程两次在 1000 MB、图形进程一次在 203 MB 被杀）
WEB = {("XPCService", "com.apple.WebKit.WebContent"): RELAXED_LIMIT_MB,
       ("XPCService", "com.apple.WebKit.GPU"): 512}
SOFT_HARD = (("ActiveSoftMemoryLimit", "ActiveHardMemoryLimit"),
             ("InactiveSoftMemoryLimit", "InactiveHardMemoryLimit"))


def _priorities(table):
    for category in table["Version4"].values():
        if not isinstance(category, dict):
            continue
        for section in category.values():
            if isinstance(section, dict):
                for entry in section.values():
                    if isinstance(entry, dict) and isinstance(entry.get("JetsamPriority"), int):
                        yield entry


def _normalize_scale(table):
    """0–210 刻度的表折回 0–21。返回是否折过。"""
    entries = list(_priorities(table))
    if not any(e["JetsamPriority"] > MAX_PRIORITY for e in entries):
        return False
    for entry in entries:
        entry["JetsamPriority"] = min(MAX_PRIORITY, round(entry["JetsamPriority"] / 10))
    return True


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
    """Active、Inactive 各写一个至少 mb 的软上限，去掉同一项的 Hard 键（Hard = 致命）。
    返回 (改前, 改后)，没变返回 None。"""
    keys = [k for pair in SOFT_HARD for k in pair]
    before = {k: entry[k] for k in keys if k in entry}
    for soft, hard in SOFT_HARD:
        values = [v for v in (entry.get(soft), entry.pop(hard, None)) if _positive(v)]
        entry[soft] = max([mb, *values])
    after = {k: entry[k] for k in keys if k in entry}
    return (before, after) if before != after else None


def _panes(table):
    """界面服务的 (类别, Label)。"""
    override = table["Version4"].get("XPCService", {}).get("Override", {})
    return [("XPCService", label) for label in override
            if label.endswith(PANE_SUFFIXES) or label in PANE_LABELS]


def limits_for(ctx):
    """(关键进程的软上限, 界面服务的软上限)，MB。1 GB 内存的机型收紧。"""
    return (768, 200) if hw(ctx)["memory"]["size"] <= 1 << 30 else (RELAXED_LIMIT_MB, PANE_LIMIT_MB)


def compose(base, relaxed_mb=RELAXED_LIMIT_MB, pane_mb=PANE_LIMIT_MB):
    """base：macOS 自带的表；两个上限见 limits_for。返回 (新表, 档位改动[(类别, Label, 旧档位, 新档位)],
    上限改动[(类别, Label, 改前, 改后)], 是否从 0–210 折回)。"""
    out = copy.deepcopy(base)
    if "Version4" not in out:
        raise ValueError("jetsam 表缺 Version4")
    rescaled = _normalize_scale(out)
    changes = []
    panes = _panes(out)
    for (default_category, label), wanted in [*TABLE.items(), *((pane, PANE_PRIORITY) for pane in panes)]:
        for name in _where(out, default_category, label):
            override = _override(out, name)
            floor = override.get("Global", {}).get("JetsamPriority", 0)
            entry = _entry(override, label)
            old = entry.get("JetsamPriority", floor)
            if wanted > old:
                entry["JetsamPriority"] = wanted
                changes.append((name, label, old, wanted))
    limits = []
    web = WEB if relaxed_mb >= RELAXED_LIMIT_MB else {}         # 1 GB 内存的机型不放宽
    for (default_category, label), mb in [*((key, relaxed_mb) for key in NONFATAL),
                                          *((pane, pane_mb) for pane in panes), *web.items()]:
        for name in _where(out, default_category, label):
            relaxed = _relax(_entry(_override(out, name), label), mb)
            if relaxed:
                limits.append((name, label, *relaxed))
    return out, changes, limits, rescaled


def source(mac):
    """macOS 用户态里唯一的那份 jetsam 表（相对路径）；没有或不止一份返回 None。"""
    found = sorted(p for p in (Path(mac) / LAUNCH_DAEMONS).glob(PREFIX + "*.plist"))
    if len(found) != 1:
        log.warn(f"jetsam：{LAUNCH_DAEMONS} 下有 {len(found)} 份 {PREFIX}*.plist（应为 1），不改 jetsam 表")
        return None
    return f"{LAUNCH_DAEMONS}/{found[0].name}"


@layer.overlay("macos-jetsam")
def build(ctx, root):
    """返回 (档位改动, 上限改动)，格式见 compose。"""
    mac = Path(ctx.mount_userland())
    rel = source(mac)
    if rel is None:
        return [], []
    table, changes, limits, rescaled = compose(plistlib.loads((mac / rel).read_bytes()), *limits_for(ctx))
    if rescaled:
        log.warn(f"jetsam：{rel} 是 0–210 刻度，已整表折回内核的 0–21")
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    (root / rel).write_bytes(plistlib.dumps(table, fmt=plistlib.FMT_BINARY))
    return changes, limits


class Jetsam(layer.Layer):
    id = "rootfs.jetsam"
    note = ("jetsam 表：WindowServer/hidd/触摸/屏幕键盘/watchdogd 19，登录与关键守护进程 18，音频蓝牙 Wi-Fi 12，Dock 等 11；"
            "显示、输入、登录、看门狗另给 1536 MB（1 GB 内存的机型 768 MB）非致命软上限（max_task_pmem 的 1024 MB 系统级上限是致命的）；"
            "系统设置面板等界面服务的软上限 15 → 300 MB、档位与 App 相同；2 GB 机型的 Safari 网页 1000 → 1536 MB、图形 200 → 512 MB")

    checkpoint_version = "web-1536mb-v1"      # 改了表就换一个值，已装的系统上 patch-rootfs 才会重写（只写系统卷上这一份 plist）

    build = staticmethod(build)

    def report(self, ctx):
        changes, limits = build(ctx)[1]
        return dict(raised=[f"{c}/{label}: {old}→{new}" for c, label, old, new in changes],
                    limits=[f"{c}/{label}: {old}→{new}" for c, label, old, new in limits])
