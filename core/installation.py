"""系统卷的绑定、挂载与布局记录（卷号、卷名来自系统记录）。"""
import json
from pathlib import Path
import re

from . import log
from .apfs import Apfs
from .slots_device import validate_slot_volume_names


def bind_volumes(ctx, system, data, preboot=None):
    minimum = ctx.t["volumes"].get("min_slice", 1)
    if system is None or data is None:
        log.die("没有绑定系统：用 --system 指定（slots list 查看已有系统）")
    if not minimum <= system <= 100 or not minimum <= data <= 100 or system == data:
        log.die(f"System/Data 需要不同的卷号，范围为 s{minimum}–s100")
    ctx.t["mounts"].update(system_b=system, data_b=data)
    ctx.t["mounts"].pop("preboot", None)
    if preboot:
        ctx.t["mounts"]["preboot"] = preboot
    ctx.t["root_part"] = system
    # xnu 22（iOS 16）的 APFS 先合成整盘 AppleAPFSMedia，卷名是 disk1sN 而不是 disk0s1sN
    device = ctx.t.get("root_device", "disk0s1s")
    args = re.sub(r"rd=disk\S+\s*", "", ctx.t["bootargs"]).strip()
    ctx.t["bootargs"] = f"rd={device}{system} {args}".strip()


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


def forget_layout(ctx):
    """卷要重建：上次记下的授权与卷身份跟着旧卷一起作废。"""
    Path(ctx.wk("layout.json")).unlink(missing_ok=True)
    ctx.hook("restore_layout", {})


class IndependentInstallation:
    def __init__(self, ctx):
        self.ctx = ctx
        self.mounted = []

    @property
    def session(self):
        return self.ctx.ssh

    @property
    def encrypted_data(self):
        return self.ctx.t.get("data_protection", "encrypted") == "encrypted"

    def mount(self, slice_no, mountpoint, ro=False, protected=False):
        self.session.mount_install_volume(slice_no, mountpoint, ro=ro, protected=protected)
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
            self.session.require_sep()
        self.select_slot_volumes()

    def select_slot_volumes(self):
        """系统模式：卷号与卷名由系统记录给出，卷必须已存在（由 volumes 阶段建立）。"""
        slot = self.ctx.slot
        apfs = Apfs(self.ctx)
        present = {v[0]: v for v in apfs.volumes()}
        single = self.ctx.t["volumes"].get("single_volume")
        for index, label in ((slot["system"], "System"), (slot["data"], "Data")):
            if index not in present:
                if single and label == "Data":
                    continue
                log.die(f"s{index} 不存在：{slot['id']} 的 {label} 卷还没建，先跑 volumes（或端到端）")
        if not single:
            encrypted = apfs.enc_state(present[slot["data"]][2]) == "encrypted"
            if encrypted != self.encrypted_data:
                log.die(f"s{slot['data']} 的保护模式与系统 {slot['id']} 的配置不符")
        if slot.get("preboot") and slot["preboot"] not in present:
            log.die(f"s{slot['preboot']} 不存在：{slot['id']} 的 Preboot 卷没了，先跑 volumes（或端到端）")
        validate_slot_volume_names(self.ctx, present.values())
        bind_volumes(self.ctx, slot["system"], slot["data"], slot.get("preboot"))
        self.ctx.hook("volumes_selected", present[slot["system"]], present.get(slot["data"]))
        self.save_layout()
        return slot["system"], slot["data"]

    def mount_system(self):
        """系统有自己的 Preboot 卷时一并挂到 private/preboot，写进去的路径和开机后一样。"""
        self.mount(self.ctx.t["mounts"]["system_b"], "/mnt6")
        if preboot := self.ctx.t["mounts"].get("preboot"):
            self.session.sh("umask 022; mkdir -p /mnt6/private/preboot")
            self.mount(preboot, "/mnt6/private/preboot")

    def mount_data(self):
        if self.encrypted_data:
            self.session.require_sep()
        self.mount(self.ctx.t["mounts"]["data_b"], self.ctx.data_mount, protected=self.encrypted_data)

    def save_layout(self):
        mounts = self.ctx.t["mounts"]
        layout = dict(target=self.ctx.t["name"], build=self.ctx.t["build"],
                      system=mounts["system_b"], data=mounts["data_b"])
        self.ctx.hook("save_layout", layout)
        Path(self.ctx.wk("layout.json")).write_text(json.dumps(layout, indent=2) + "\n")

    def close(self):
        while self.mounted:
            mountpoint = self.mounted[-1]
            # 有的收尾补丁（13 的 rootfs.finish）自己已经卸过；仍挂着却卸不掉的照样报错
            self.session.sh(f'if /sbin/mount | grep -q " on {mountpoint} ("; then /sbin/umount {mountpoint}; fi')
            self.mounted.pop()
