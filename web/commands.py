"""页面上的操作 → refract.py 命令行。"""
import os
import sys

from web import privilege
from web.paths import REPO

CLI = [sys.executable, os.path.join(REPO, "refract.py")]
SYSTEM_STAGES = {"volumes", "rootfs", "patch-rootfs", "install", "all", "build", "boot"}    # 必须带 --system
# 只有 Linux 需要 root（apfs-fuse 读系统镜像、usbmuxd）；macOS 上普通用户就能完整读镜像（core/rootread）
NEEDS_SUDO = sys.platform != "darwin"
SUDO_STAGES = {"rootfs", "patch-rootfs", "build", "boot", "install", "all"} if NEEDS_SUDO else set()
SUDO_ACTIONS = {"snapshot", "format", "delete", "adopt", "rebind", "boot", "rebuild"} if NEEDS_SUDO else set()
# 只读设备，但会起 ramdisk（SSH + iproxy）：有 root 的残留 iproxy 时才要密码
RAMDISK_STAGES = {"ramdisk", "extract-im4m", "volumes"}
RAMDISK_ACTIONS = {"identify", "llb-status", "llb-dfu", "llb-restore"}


def stage_args(b):
    """有系统时只传 --system：feature、越狱方式、Data 加密、boot-args 都取自系统记录。
    还没有系统时只能跑不作用于系统的阶段，list 带上页面上勾选的 feature 作预览。"""
    stage, system = b["stage"], b.get("system")
    args = [*CLI, stage]
    if system:
        args += ["--system", system]
    else:
        args += ["--target", b.get("target") or "n56-ios13"]
        if stage == "list" and "features" in b:
            args += ["--features", ",".join(b["features"])]
            if b.get("jailbreak_mode"):
                args += ["--jailbreak-mode", b["jailbreak_mode"]]
    if b.get("experimental"):
        args.append("--allow-experimental")
    if b.get("noid"):
        args.append("--no-identity-check")
    if stage == "all" and b.get("llb_mode") in ("dfu", "restore"):
        args += ["--llb", b["llb_mode"]]
    if stage in ("all", "volumes") and b.get("keep_data"):
        args.append("--keep-data")
    return args


def action_args(b):
    """系统与分区、LLB 的设备操作；不认识的操作返回 None。"""
    from core import slots
    action = b.get("action")
    if action in ("llb-status", "llb-dfu", "llb-restore"):
        return [*CLI, "llb", action.removeprefix("llb-")]
    tail = {
        "identify": ["identify"], "verify": ["verify"], "snapshot": ["snapshot"], "rebind": ["rebind-device"],
        "format": ["format", b.get("slice", "")],
        "delete": ["delete", b.get("id", "")],
        "boot": ["boot", b.get("id", "")],
        "rebuild": ["rebuild", b.get("id", "")],
        "rename": ["rename", b.get("id", ""), *([b["name"]] if b.get("name") else [])],
        "adopt": ["adopt", b.get("version", ""), b.get("system", ""), b.get("data", "")],
    }.get(action)
    if tail is None:
        return None
    args = [*CLI, "slots"]
    if b.get("target") in slots.VERSION_TARGETS.values():      # 用当前选中系统那个版本的 ramdisk
        args += ["--target", b["target"]]
    if b.get("experimental"):
        args.append("--allow-experimental")
    return args + tail


def run_stage(b):
    from core import slots
    stage, system = b["stage"], b.get("system")
    if stage in SYSTEM_STAGES and not system:
        return {"ok": False, "reason": "need-system"}
    if b.get("dry"):                            # 演练已删掉；还开着的旧页面会带着它来，不能当真的跑
        raise ValueError("页面是旧版本，刷新后再试")
    if stage == "boot" and system == slots.NATIVE:      # 原机系统没有记录：走 slots boot
        args = action_args({"action": "boot", "id": system})
    else:
        args = stage_args(b)
    needs_root = stage in SUDO_STAGES or stage in RAMDISK_STAGES and privilege.stale_root_proxies()
    return privilege.start(args, stage, b.get("password"), needs_root, b.get("theme"))


def run_action(b):
    args = action_args(b)
    if args is None:
        raise ValueError(f"不认识的操作 {b.get('action')}")
    action = b["action"]
    needs_root = action in SUDO_ACTIONS or action in RAMDISK_ACTIONS and privilege.stale_root_proxies()
    return privilege.start(args, action, b.get("password"), needs_root, b.get("theme"))
