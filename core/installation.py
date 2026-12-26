"""系统卷的绑定、挂载与布局记录（卷号、卷名来自系统记录）。"""
import json
from pathlib import Path
import re
import subprocess
import sys

from . import log
from .apfs import Apfs
from .mountpoints import N66_DATA, check_volume, data_mountpoint
from .slots_device import validate_slot_volume_names


def bind_volumes(ctx, system, data):
    minimum = ctx.t["volumes"].get("min_slice", 1)
    if system is None or data is None:
        log.die("没有绑定系统：用 --system 指定（slots list 查看已有系统）")
    if ctx.t.get("device", {}).get("preserve_native") and any(
            index in ctx.t["slices"].values() for index in (system, data)):
        log.die("安装目标与原机保留卷冲突，拒绝绑定")
    if not minimum <= system <= 100 or not minimum <= data <= 100 or system == data:
        log.die(f"System/Data 需要不同的卷号，范围为 s{minimum}–s100")
    ctx.t["mounts"].update(system_b=system, data_b=data)
    ctx.t["root_part"] = system
    # xnu 22（iOS 16）的 APFS 先合成整盘 AppleAPFSMedia，卷名是 disk1sN 而不是 disk0s1sN
    device = ctx.t.get("root_device", "disk0s1s")
    args = re.sub(r"rd=disk\S+\s*", "", ctx.t["bootargs"]).strip()
    ctx.t["bootargs"] = f"rd={device}{system} {args}"


def restore_layout(ctx):
    """读回上一阶段留下的布局（跨进程的 iOS 15 Data 创建授权与卷身份）。卷号以系统记录为准，
    记录里的分区和布局不一致时，布局里的授权与身份都不沿用。"""
    path = Path(ctx.wk("layout.json"))
    if path.is_file():
        layout = json.loads(path.read_text())
        if layout["target"] != ctx.t["name"] or layout["build"] != ctx.t.get("build"):
            log.die("工作目录属于另一系统目标，请更换 --workdir")
        if (layout["system"], layout["data"]) != (ctx.slot["system"], ctx.slot["data"]):
            return
        ctx.hook("restore_layout", layout)


class IndependentInstallation:
    def __init__(self, ctx):
        self.ctx = ctx
        self.mounted = []
        self._failed_close = None

    @property
    def session(self):
        return self.ctx.ssh

    @property
    def encrypted_data(self):
        return self.ctx.t.get("data_protection", "encrypted") == "encrypted"

    def mount(self, slice_no, mountpoint, ro=False, protected=False):
        self.session.mount_install_volume(slice_no, mountpoint, ro=ro, protected=protected)
        if mountpoint == N66_DATA and data_mountpoint(self.ctx.t) == N66_DATA:
            check_volume(self.session.sh("/sbin/mount").decode(errors="replace").splitlines(),
                         slice_no, mountpoint, readonly=ro, protected=protected)
        if mountpoint not in self.mounted:
            self.mounted.append(mountpoint)

    def prepare(self, create=False):
        self.session.verify_ramdisk()
        if not getattr(self.ctx, "donor_dir", None):
            self.mount(self.ctx.t["mounts"]["native"], "/mnt1", ro=True)
            mounts = self.session.sh("/sbin/mount").decode()
            if not any("disk0s1s1 on /mnt1 " in line and "read-only" in line for line in mounts.splitlines()):
                log.die("SystemA 需要只读挂载")
        self.ctx.verify_device_system(self.session)
        if create and self.encrypted_data:
            self.session.require_data_sep()
        self.select_slot_volumes()
        if not create:
            self.ctx.hook("before_rootfs_changes")

    def select_slot_volumes(self):
        """系统模式：卷号与卷名由系统记录给出，卷必须已存在（由 volumes 阶段建立）。"""
        slot = self.ctx.slot
        apfs = Apfs(self.ctx)
        present = {v[0]: v for v in apfs.volumes()}
        for index, label in ((slot["system"], "System"), (slot["data"], "Data")):
            if index not in present:
                log.die(f"s{index} 不存在：{slot['id']} 的 {label} 卷还没建，先跑 volumes（或端到端）")
        encrypted = apfs.enc_state(present[slot["data"]][2]) == "encrypted"
        if encrypted != self.encrypted_data:
            log.die(f"s{slot['data']} 的保护模式与系统 {slot['id']} 的配置不符")
        validate_slot_volume_names(self.ctx, present.values())
        bind_volumes(self.ctx, slot["system"], slot["data"])
        self.ctx.hook("volumes_selected", present[slot["system"]], present[slot["data"]])
        self.save_layout()
        return slot["system"], slot["data"]

    def mount_system(self):
        self.mount(self.ctx.t["mounts"]["system_b"], "/mnt6")

    def mount_data(self):
        point = data_mountpoint(self.ctx.t)
        index = self.ctx.t["mounts"]["data_b"]
        if point == N66_DATA:
            if (type(index) is not int or not 1 <= index <= 100 or index in self.ctx.t["slices"].values()
                    or index == self.ctx.t["mounts"]["system_b"]):
                log.die("目标 Data 卷号无效或属于原机保留卷")
            mounts = self.session.sh("/sbin/mount").decode(errors="replace").splitlines()
            if check_volume(mounts, index, point, allow_free=True, protected=self.encrypted_data):
                if self.encrypted_data and point not in self.mounted:
                    log.die("无法确认已有 Data 挂载使用 protect，保留该挂载并停止")
                return point  # 已有挂载不归本次安装所有。
        if self.encrypted_data:
            self.session.require_data_sep()
        self.mount(index, point, protected=self.encrypted_data)
        return point

    def save_layout(self):
        mounts = self.ctx.t["mounts"]
        layout = dict(target=self.ctx.t["name"], build=self.ctx.t["build"],
                      system=mounts["system_b"], data=mounts["data_b"])
        self.ctx.hook("save_layout", layout)
        Path(self.ctx.wk("layout.json")).write_text(json.dumps(layout, indent=2) + "\n")

    def close(self):
        # 阶段和 Flow 都有 finally。同一异常向外传播时，不重复尝试失败的卸载。
        original = sys.exc_info()[1]
        if original is not None and original is self._failed_close:
            return
        self._failed_close = None
        while self.mounted:
            mountpoint = self.mounted[-1]
            try:
                self.session.sh(f"/sbin/umount {mountpoint}")
            except (log.Die, subprocess.TimeoutExpired, OSError) as failure:
                self._failed_close = original if original is not None else failure
                log.warn("未确认卸载：" + "、".join(reversed(self.mounted)))
                if original is None:
                    raise
                return
            self.mounted.pop()
