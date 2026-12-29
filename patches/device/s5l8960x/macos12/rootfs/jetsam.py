"""J85（1 GB 内存）上 macOS 12 用户态的 jetsam 表：保住显示、输入、登录与关键守护进程，软上限收紧适配 1 GB RAM。"""
import copy
import plistlib
import shutil
from pathlib import Path

from core import log
from core.patch import Patch

LAUNCH_DAEMONS = "System/Library/LaunchDaemons"
PREFIX = "com.apple.jetsamproperties."
MAX_PRIORITY = 21

CRITICAL = 19
SYSTEM = 18
ACCESSORY = 12
SHELL = 11
TABLE = {
    ("Daemon", "com.apple.WindowServer"): CRITICAL,
    ("Daemon", "com.apple.hidd"): CRITICAL,
    ("Daemon", "com.refract.trackpadd"): CRITICAL,
    ("Daemon", "com.refract.osk"): CRITICAL,
    ("Daemon", "com.refract.osk-login"): CRITICAL,
    ("Daemon", "com.apple.watchdogd"): CRITICAL,
    ("App", "com.apple.loginwindow"): SYSTEM,
    ("Daemon", "com.refract.osk-grant"): SYSTEM,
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
    ("Daemon", "com.apple.driverkitd"): SYSTEM,
    ("Daemon", "com.apple.mobile.keybagd"): SYSTEM,
    ("Daemon", "com.apple.cfprefsd.xpc.daemon"): SYSTEM,
    ("Daemon", "com.apple.distnoted.xpc.daemon"): SYSTEM,
    ("Daemon", "com.apple.trustd"): SYSTEM,
    ("Daemon", "com.apple.tccd.system"): SYSTEM,
    ("Daemon", "com.apple.sandboxd"): SYSTEM,
    ("Daemon", "com.refract.sshd"): SYSTEM,
    ("Daemon", "com.refract.console"): SYSTEM,
    ("Daemon", "com.apple.audio.coreaudiod"): ACCESSORY,
    ("Daemon", "com.apple.bluetoothd"): ACCESSORY,
    ("Daemon", "com.apple.airportd"): ACCESSORY,
    ("Daemon", "com.apple.mDNSResponder"): ACCESSORY,
    ("App", "com.apple.Dock.agent"): SHELL,
    ("App", "com.apple.SystemUIServer.agent"): SHELL,
    ("App", "com.apple.controlcenter"): SHELL,
    ("App", "com.apple.notificationcenterui.agent"): SHELL,
    ("App", "com.apple.finder"): SHELL,
    ("App", "com.apple.Finder"): SHELL,
}
ALIASES = {"com.apple.Finder": "com.apple.finder"}

RELAXED_LIMIT_MB = 768
NONFATAL = (
    ("Daemon", "com.apple.WindowServer"),
    ("Daemon", "com.apple.hidd"),
    ("Daemon", "com.refract.trackpadd"),
    ("Daemon", "com.refract.osk"),
    ("Daemon", "com.refract.osk-login"),
    ("Daemon", "com.apple.watchdogd"),
    ("App", "com.apple.loginwindow"),
)
PANE_SUFFIXES = (".remoteservice", "ViewService", "RemoteService")
PANE_LABELS = ("com.apple.systempreferences.legacyLoader.arm64",)
PANE_LIMIT_MB = 200
PANE_PRIORITY = 1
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
    entries = list(_priorities(table))
    if not any(e["JetsamPriority"] > MAX_PRIORITY for e in entries):
        return False
    for entry in entries:
        entry["JetsamPriority"] = min(MAX_PRIORITY, round(entry["JetsamPriority"] / 10))
    return True


def _categories(table, label):
    return [name for name, category in table["Version4"].items()
            if isinstance(category, dict) and label in category.get("Override", {})]


def _where(table, default_category, label):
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
    keys = [k for pair in SOFT_HARD for k in pair]
    before = {k: entry[k] for k in keys if k in entry}
    for soft, hard in SOFT_HARD:
        values = [v for v in (entry.get(soft), entry.pop(hard, None)) if _positive(v)]
        entry[soft] = max([mb, *values])
    after = {k: entry[k] for k in keys if k in entry}
    return (before, after) if before != after else None


def _panes(table):
    override = table["Version4"].get("XPCService", {}).get("Override", {})
    return [("XPCService", label) for label in override
            if label.endswith(PANE_SUFFIXES) or label in PANE_LABELS]


def compose(base):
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
    for (default_category, label), mb in [*((key, RELAXED_LIMIT_MB) for key in NONFATAL),
                                          *((pane, PANE_LIMIT_MB) for pane in panes)]:
        for name in _where(out, default_category, label):
            relaxed = _relax(_entry(_override(out, name), label), mb)
            if relaxed:
                limits.append((name, label, *relaxed))
    return out, changes, limits, rescaled


def source(mac):
    found = sorted(p for p in (Path(mac) / LAUNCH_DAEMONS).glob(PREFIX + "*.plist"))
    if len(found) != 1:
        log.warn(f"jetsam：{LAUNCH_DAEMONS} 下有 {len(found)} 份 {PREFIX}*.plist（应为 1），不改 jetsam 表")
        return None
    return f"{LAUNCH_DAEMONS}/{found[0].name}"


def work_dir(ctx):
    return Path(ctx.wk("macos-jetsam"))


def build(ctx):
    root = work_dir(ctx) / "root"
    shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True)
    mac = Path(ctx.mount_userland())
    rel = source(mac)
    if rel is None:
        return root, [], []
    table, changes, limits, rescaled = compose(plistlib.loads((mac / rel).read_bytes()))
    if rescaled:
        log.warn(f"jetsam：{rel} 是 0–210 刻度，已整表折回内核的 0–21")
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    (root / rel).write_bytes(plistlib.dumps(table, fmt=plistlib.FMT_BINARY))
    return root, changes, limits


class Jetsam(Patch):
    id = "rootfs.jetsam"
    layer = "rootfs"
    role = "overlay"
    feature = "macos"
    requires = ("rootfs.userland",)
    note = "J85 1 GB 内存 jetsam 表：保住 WindowServer/hidd/触摸/登录与关键守护进程，软上限 768 MB"
    checkpoint_version = "j85-1gb-v1"

    def replaces(self, ctx):
        from core.patch import files_under
        return files_under(build(ctx)[0])

    def apply(self, ctx, art=None):
        root, changes, limits = build(ctx)
        ctx.patch_reports[self.id] = dict(raised=[f"{c}/{label}: {old}→{new}" for c, label, old, new in changes],
                                          limits=[f"{c}/{label}: {old}→{new}" for c, label, old, new in limits])
        ctx.installation.mount_system()
        ctx.ssh.deploy_layer(root)
        ctx.ssh.sync()
