"""共享构建、安装和启动管线。"""
import hashlib
import os
import plistlib
import shutil
from concurrent.futures import ThreadPoolExecutor
import subprocess
import sys
import json
import zipfile
from pathlib import Path

from . import log
from .context import REPO
from .ramdisk import Ramdisk
from .apfs import Apfs
from .tools import Tools, run, wait_mode
from . import bootlogo, firmware, kcversion
from .trustcache import TrustCache
from .installation import IndependentInstallation, bind_volumes, restore_layout
from .volume_inventory import inventory, print_inventory
from .jailbreak_mode import ios_major, selected_mode, manifest_mode, require_backend

# rootfs 整个写完后在断点目录里留的完成标记（不是补丁 id）；volumes / rootfs 开始时随断点一起清掉
ROOTFS_DONE = "@rootfs-stream-complete"


def rootfs_complete(ctx):
    """这个工作目录对应的 System 上，rootfs 是否完整写完过（中断的写入没有标记）。"""
    return os.path.isfile(os.path.join(ctx.wk(".checkpoints"), ROOTFS_DONE))


class Flow:
    def __init__(self, ctx, selection, identity_check=True):
        self.ctx = ctx
        self.sel = selection
        self.t = ctx.tools = Tools(ctx)
        self.rd = Ramdisk(ctx)
        self.identity_check = identity_check
        ctx.final_kernel = self._final_kernel
        if ctx.slot:
            # 系统记录给出卷号与卷名，独立卷流程接管（见 core/slots.py）
            ctx.t["volumes"] = {**ctx.t.get("volumes", {}), "mode": "independent",
                                "names": dict(ctx.slot["names"]), "min_slice": 1}
            restore_layout(ctx)
            bind_volumes(ctx, ctx.slot["system"], ctx.slot["data"])
            ctx.installation = IndependentInstallation(ctx)

    def _jailbreak_guard(self, stage):
        try:
            require_backend(self.ctx.t, stage,
                            palera1n_active=any(p.id == "kc.palera1n" for p in self.sel.get("kc", ())))
        except ValueError as exc:
            log.die(str(exc))

    def close(self):
        if self.ctx.installation and self.ctx.installation.mounted:
            self.ctx.installation.close()
        self.ctx.close_source_mounts()
        self.rd.close()

    # ============================ init ===============================
    def init(self, install=True):
        """进 ramdisk 前补齐：donor、IPSW 派生输入、SSH ramdisk、解密 iBSS/iBEC。已有的直接跳过。
        install=False：只是进 ramdisk 看看，装系统才用的整包 IPSW 和越狱包先不下。"""
        sys.path.insert(0, os.path.join(REPO, "tools"))
        try:
            import setup
        finally:
            sys.path.pop(0)
        # checkra1n 只给 13/14 用；15 只有 rootful 借用它的 dropbear/bash
        setup.ensure_donors(checkra1n=ios_major(self.ctx.t) < 15 or selected_mode(self.ctx.t) == "rootful")
        setup.ensure_firmware_tools()
        for key in self.ctx.t["derived"]:
            self.ctx.derived(key)
        if install:
            self.ctx.ensure_ipsws()
            self._fetch()
        self._ensure_sshramdisk()
        self._ensure_iboot()
        log.log("donor 与派生输入已就绪。")

    def _fetch(self):
        """下好各步骤要用的包（越狱等），已有的跳过。patch-rootfs、build 可以不经过 init 单独跑，开头也要补。"""
        for p in self.sel.get("rootfs", []):
            p.fetch(self.ctx)

    def _ensure_sshramdisk(self):
        """缺 SSH ramdisk 时用 SSHRD_Script 生成（脚本会读取机型并等待设备进入 DFU）。
        设备已经在 ramdisk 里就用不着镜像，下次从 DFU 进 ramdisk 时再生成。"""
        if self.rd.missing_images() and self.rd.ready():
            log.log("设备已在 ramdisk 里，先不生成镜像。")
            return
        self.rd.ensure_images()

    # ============================ ramdisk ============================
    def ramdisk(self, only=False):
        # 识别分区要先进 ramdisk；之后的阶段（含端到端）直接沿用正在运行的 ramdisk。
        if self.rd.ready():
            log.log("ramdisk 已在运行（SSH 已连通），跳过引导。")
            return
        self.init(install=not only)     # 进 ramdisk 之后就没有 DFU 了，需要 DFU 的准备全在这里做完
        log.log(f"进入 iOS {self.ctx.t['ramdisk_version']} SSH ramdisk…")
        self.rd.boot(only)

    def _need_ramdisk(self):
        self.rd.ensure()
        if self.ctx.slot:
            # 安装会清空分区：先确认连接的设备就是记录里的那台。
            from .slots_cli import bind_identity
            from .slots import SlotError
            try:
                bind_identity(self.rd)
            except SlotError as exc:
                log.die(str(exc))
            self._auto_donor()
            self._refresh_donor()

    def _before_write(self):
        """要写设备的阶段用它代替 _need_ramdisk：设备核对过、donor 快照也抓好之后，写之前先备份 state/。"""
        self._need_ramdisk()
        from . import state_backup
        state_backup.before()

    def _auto_donor(self):
        """新设备或刷机后（这一代还没有 donor 快照）第一次写盘：s1 上还是原机系统，先从 s1 抓快照。"""
        if not getattr(self.ctx, "donor_auto", False) or self.ctx.donor_dir:
            return
        from . import slots_device
        from .slots_cli import SOURCE_BUILD, _donor_dir, _state, donor_ready
        state = _state()
        dest = _donor_dir(state)
        from . import donors
        log.log("这一代还没有原机快照：先从 s1 的原机系统抓取…")
        try:
            slots_device.snapshot_device(self.ctx, self.rd, dest, state["device_id"], SOURCE_BUILD)
        except donors.DonorError as exc:
            log.die(f"自动抓原机快照失败（s1 上可能已不是原机系统）：{exc}")
        if not donor_ready(_state()):
            log.die("原机快照抓取后校验不通过")
        self.ctx.donor_dir = dest
        self.ctx._donor_checked = True

    def _refresh_donor(self):
        """快照里有每次刷机都会变的个性化文件（SEP 固件、基带票据）。设备刷过机后旧快照不能用，
        iOS 12 还在时比对一次，不一致就从 s1 重新生成。每次运行只查一次。"""
        donor = getattr(self.ctx, "donor_dir", None)
        if not donor or getattr(self.ctx, "_donor_checked", False):
            return
        from . import donors, slots
        from .slots_cli import SOURCE_BUILD, _state
        if slots.content_of(_state(), slots.ORIGINAL_SLICES[0]) != slots.purpose(slots.NATIVE, "Sys"):
            # s1 上已不是原机系统（覆盖 s1s2 安装后是这个系统自己）：没有可比对的，沿用快照
            self.ctx._donor_checked = True
            return
        try:
            donors.refresh_if_stale(self.rd, self.ctx.t["mounts"]["native"], donor,
                                    os.path.basename(donor), SOURCE_BUILD)
        except donors.DonorError as exc:
            log.die(f"原机快照更新失败：{exc}")
        self.ctx._donor_checked = True

    def _slot_prepare_volumes(self):
        """安装的卷准备：Data 删卷重建（--keep-data 时保留），缺的卷按记录的号新建，清空 System。

        加密 Data 的卷密钥由 systembag 保护，只清空文件再建新 systembag，旧卷密钥就解不开了，所以删卷重建。
        设备上已有的卷，名字必须是这个系统的（s1 原机 System 除外，由 donor 门禁把关），否则一律不碰。
        每清空一个分区就记一次：中途失败时，记录不会再说它还是原内容。
        """
        from .slots_device import (check_replaceable, delete_slice, ensure_slot_volumes, slot_volume_name,
                                   volume_name, volume_role, wipe_slice)
        from . import slots
        from .slots_cli import _state, state_path, workdir_of
        slot, state = self.ctx.slot, _state()
        old = slots.replaced_by(state, slot["id"])
        self.ctx.replaced_names = tuple(state["systems"][old]["names"].values()) if old else ()

        keep = getattr(self.ctx, "keep_data", False)

        def mark(number):
            def change(s):
                s = slots.mark_formatted(slots.take_over(s, slot["id"]), number)
                return slots.keep_data(s, slot["id"]) if keep else s
            slots.mutate(state_path(), change)
            if old:
                shutil.rmtree(workdir_of(old), ignore_errors=True)       # 旧系统的启动包没用了

        single = self.ctx.t["volumes"].get("single_volume")
        present = {v[0]: v for v in Apfs(self.ctx).volumes()}
        self.ctx.slice_kinds = {int(n): info.get("kind") for n, info in (state.get("identified") or {}).items()}
        check_replaceable(self.ctx, present.values())
        from patches.lib.keys import bagkey, keep_data
        if not single:
            if keep:
                if slot["data"] not in present:
                    log.die(f"s{slot['data']} 不存在，没有数据可保留")
                keep_data.check(self.ctx, state, Apfs(self.ctx).enc_state(present[slot["data"]][2]) == "encrypted")
            if bagkey.wanted(self.sel):
                bagkey.reserve(self.ctx, self.rd, slot["data"])      # 删任何卷之前：放不下就在这里停
            if keep:
                if volume_name(present[slot["data"]]) != slot_volume_name(slot, "Data"):
                    Apfs(self.ctx).update_superblocks({slot["data"]: {"name": slot_volume_name(slot, "Data")}}, write=True)
            elif slot["data"] in present:
                delete_slice(self.ctx, self.rd, slot["data"])
            if not keep:
                mark(slot["data"])
        current = present.get(slot["system"])
        if current and volume_name(current) != slot_volume_name(slot, "Sys") and (
                volume_role(current) not in (0, 1) or Apfs(self.ctx).enc_state(current[2]) == "encrypted"):
            # 拿 Data 类的卷做 System：加密状态和 role 都不对，删掉按 System 新建，不能原样清空
            delete_slice(self.ctx, self.rd, slot["system"])
            mark(slot["system"])
            del present[slot["system"]]
        elif current and volume_name(current) != slot_volume_name(slot, "Sys"):
            Apfs(self.ctx).update_superblocks({slot["system"]: {"name": slot_volume_name(slot, "Sys")}}, write=True)
        ensure_slot_volumes(self.ctx, self.rd)
        if slot["system"] in present:
            wipe_slice(self.ctx, self.rd, slot["system"], encrypted=False,
                       on_deleted=lambda: mark(slot["system"]))
        mark(slot["system"])
        change = {}
        if self.ctx.t["volumes"].get("volume_group"):
            # macOS 卷组：System 的 inode 从高位区间分配，必须在铺内容之前切（之后建的文件才不和 Data 撞号）；
            # role 也提前设成 System：设 firmlink 的 fsctl 只认 System 卷（改超级块不过角色唯一性检查）
            from . import apfs as apfs_mod
            change.update(role=1, next_obj_id=apfs_mod.SYSTEM_INO_BASE,
                          features_or=apfs_mod.VOLGRP_SYSTEM_INO_SPACE)
        if change:
            Apfs(self.ctx).update_superblocks({slot["system"]: change}, write=True)
        if keep and not keep_data.is_mac(slot["version"]):
            keep_data.clean(self.ctx)

    def status(self):
        self._need_ramdisk()
        print_inventory(inventory(self.ctx, self.rd))

    # ============================ extract-im4m =======================
    def extract_im4m(self):
        """刷机后重提本机 IM4M（APTicket）：从 LLB 位置（/dev/disk2）里的 img4 取出 → <这一代>/IM4M.bin，
        读到原版 LLB 时顺带更新 <这一代>/llb/<ECID>/llb.img4 备份。

        ⚠ 刷机后 onboard APTicket 变化；所有启动组件用 -M 签名，必须先跑本步产出本地新件，
          否则 build 无法签名。
        """
        self._need_ramdisk()
        from .llb import Llb
        return Llb(self.ctx, self.rd).extract_im4m()

    # ============================ volumes ============================
    def volumes(self):
        self._jailbreak_guard("volumes")
        self._before_write()
        self._clear_checkpoints()      # System 会被清空，之前的断点全部作废
        try:
            self._slot_prepare_volumes()
            self.ctx.installation.prepare(create=True)
            Apfs(self.ctx).list()
        finally:
            self.ctx.installation.close()

    # ============================ rootfs =============================
    def rootfs(self):
        self._jailbreak_guard("rootfs")
        self.ctx.hook("before_stage", "rootfs")
        self._before_write()
        self._respect_data()
        # 记"未装"、清断点推迟到第一次以读写方式挂 System 时（见 Ramdisk.mount）：
        # 写入之前就失败或被取消（准备、donor 门禁、构建改写层…），System 原样未动，现有系统照常能启动
        self.ctx.before_system_rw = self._system_write_starts
        try:
            self.ctx.installation.prepare()
            self._run_patches(["stream"])
            Path(self._checkpoint_dir(), ROOTFS_DONE).write_text("")
        finally:
            self.ctx.before_system_rw = None
            if self.ctx.installation:
                self.ctx.installation.close()
            self.ctx.close_source_mounts()

    def _respect_data(self):
        """卷建好以后，Data 该新铺还是保留以系统记录为准，和这次有没有写 --keep-data 无关。"""
        if self.ctx.slot:
            from .slots import keeps_data
            from .slots_cli import _state
            self.ctx.keep_data = keeps_data(_state()["systems"][self.ctx.slot["id"]])

    def _system_write_starts(self):
        """rootfs 阶段第一次读写挂载 System（任何写入之前）时调用一次：之前的断点作废；
        系统记录里它不再是装好的系统（写完之前中断不能仍记为已装）。

        记账失败会让这次挂载连同整个 rootfs 中止，System 不会在记录仍说"已装"时被改写。"""
        self.ctx.before_system_rw = None          # 只触发一次
        self._clear_checkpoints()
        if self.ctx.slot:
            from . import slots
            from .slots_cli import state_path
            sid = self.ctx.slot["id"]
            slots.mutate(state_path(), lambda s: slots.mark_not_installed(s, sid))
            log.log(f"开始改写 s{self.ctx.t['mounts']['system_b']}：{sid} 记为未装，写完并打完补丁后再记为已装")

    # ============================ patch-rootfs =======================
    def patch_rootfs(self, finalize_only=False):
        self._jailbreak_guard("patch-rootfs")
        self.ctx.hook("before_stage", "patch-rootfs")
        self._fetch()
        self._before_write()
        self._respect_data()
        try:
            self.ctx.installation.prepare()
            self.ctx.hook("before_system_write")
            self.ctx.installation.mount_system()
            if finalize_only:
                self._clear_checkpoints(only=[p.id for p in self.sel["rootfs"] if p.role == "finalize"])
            roles = ["finalize"] if finalize_only else ["overlay", "finalize"]
            self._run_patches(roles)
            if self.ctx.slot and not self.ctx.t["volumes"].get("single_volume"):
                # Data 根目录写系统编号，之后识别分区时据此认出它属于哪个系统。
                # 已有标记就不动：系统开过机后加密 Data 上的文件在 ramdisk 里读写都是 EPERM（没有解锁的类密钥），
                # 标记只在 volumes 重建 Data 后缺失，那时是新卷，可以写。
                from .slots import DATA_MARKER
                from .slots_device import write_data_marker
                self.ctx.installation.mount_data()
                if self.rd.sh(f"test -e /mnt7{DATA_MARKER} && echo yes || true").strip() == b"yes":
                    log.log("Data 上已有系统标记，保留")
                else:
                    write_data_marker(self.rd, self.ctx.slot["id"])
                from patches.lib.keys import bagkey
                if bagkey.wanted(self.sel):
                    bagkey.adopt(self.ctx, self.rd, self.ctx.slot["data"])
                if self.ctx.t["version"] == "macos12":
                    from . import online
                    try:
                        online.remember(self.ctx, self.sel, self.rd)
                    except (Exception, log.Die) as exc:      # 只影响以后的在线更新，不算安装失败
                        log.warn(f"没记下这次装的文件，以后在线更新要 --adopt：{exc}")
        finally:
            if self.ctx.installation:
                self.ctx.installation.close()
            self.ctx.close_source_mounts()

    def rootfs_finalize(self):
        self.patch_rootfs(finalize_only=True)

    def install(self):
        self._jailbreak_guard("install")
        self.ctx.hook("before_stage", "install")
        self.volumes()
        self.rootfs()
        self.patch_rootfs()

    def _checkpoint_dir(self):
        return self.ctx.wk(".checkpoints")

    def _clear_checkpoints(self, only=None):
        """清断点标记。only 为 None 时全清；否则只清列出的补丁 id。

        System 卷没变时，s4 上已经完成的补丁不能因为 Data 重建而被重跑（非幂等的守卫会误判）。
        """
        path = self._checkpoint_dir()
        if os.path.isdir(path):
            for name in os.listdir(path):
                if only is None or name in only:
                    os.remove(os.path.join(path, name))

    def _run_patches(self, roles):
        """跑 rootfs 层中指定 role 的 patch（按注册表已排好的顺序）。

        每个 patch 成功后写一个完成标记；同一 workdir 重跑时跳过已完成的 patch，
        标记由 volumes / rootfs 阶段清空，避免设备被重建后误跳；标记里带代码指纹，补丁改过就重跑。
        """
        from .deployed import Deployed
        from .patch import code_digest
        ran = skipped = 0
        resumable = "stream" not in roles
        if "stream" in roles:
            # 后面的 overlay/finalize 会整文件替换或删除的路径：写系统时跳过（Patch.replaces）
            self.ctx.stream_skip = set()
            for p in self.sel.get("rootfs", []):
                if p.role in ("overlay", "finalize"):
                    self.ctx.stream_skip |= {str(x).lstrip("/") for x in p.replaces(self.ctx)}
            if self.ctx.stream_skip:
                log.log(f"写系统跳过 {len(self.ctx.stream_skip)} 个由后续补丁替换/删除的文件")
        ckpt = self._checkpoint_dir()
        os.makedirs(ckpt, exist_ok=True)
        for p in self.sel.get("rootfs", []):
            if p.role not in roles:
                continue
            marker = Path(ckpt, p.id)
            now = f"{self._marker_version(p)}|code={code_digest(p)}"
            if resumable and self._checkpointed(p):
                if marker.read_text() != now:
                    marker.write_text(f"{now}|kept")
                log.log(f"✓ {p.id} 已完成（断点），跳过")
                skipped += 1
                continue
            log.log(f"→ {p.id}")
            if resumable:
                if not ran:
                    self._trustcache_outdated()
                self.ctx.deployed = Deployed(ckpt, p.id, fresh=not marker.exists(), owned=lambda p=p: self._written_later(p))
            try:
                p.apply(self.ctx)
                if resumable:
                    self.ctx.deployed.finish()
            finally:
                self.ctx.deployed = None
            if resumable:
                marker.write_text(now)
            ran += 1
        log.log(f"rootfs {roles} 完成，执行 {ran} 个 patch，断点跳过 {skipped} 个。")

    def _checkpointed(self, p):
        """补丁按断点算完成了。没带代码指纹、或指纹还没算 tools/ 的是以前留下的断点，照旧认；_run_patches 顺便补上现在的指纹，
        以后改了代码才会重跑。设备上的文件不一定是现在的代码装的，记成 kept（见 _rootfs_behind）。"""
        from .patch import code_digest
        marker = Path(self._checkpoint_dir(), p.id)
        if not getattr(p, "resumable", True) or not marker.exists():
            return False
        version = self._marker_version(p)
        now = f"{version}|code={code_digest(p)}"
        return marker.read_text() in (now, f"{now}|kept", version, f"{version}|code={code_digest(p, tools=False)}")

    def _written_later(self, p):
        """排在 p 后面、已完成（这次不会重跑）的补丁写过的系统文件。没有写入记录的按它声明的 replaces 算。"""
        from .deployed import Deployed
        patches = self.sel["rootfs"]
        paths = set()
        for later in patches[patches.index(p) + 1:]:
            if later.role in ("overlay", "finalize") and self._checkpointed(later):
                record = Deployed.load(self._checkpoint_dir(), later.id)
                paths |= {str(x).lstrip("/") for x in later.replaces(self.ctx)} if record is None else record.keys()
        return paths

    def mark_updated(self, patches, stale=()):
        """在线更新（core/online.py）换完文件：patches 记成现在的代码装的；stale 说不准了，下次 patch-rootfs 重跑。"""
        from .patch import code_digest
        ckpt = Path(self._checkpoint_dir())
        patches, stale = ([p for p in ps if p.role in ("overlay", "finalize") and (ckpt / p.id).is_file()] for ps in (patches, stale))
        for p in patches:
            (ckpt / p.id).write_text(f"{self._marker_version(p)}|code={code_digest(p)}")
        for p in stale:
            (ckpt / p.id).write_text("online-rollback")
        for p in (*patches, *stale):                 # 写入记录按整文件重算，不沿用以前的
            (ckpt / f"{p.id}.files").unlink(missing_ok=True)
        self._trustcache_outdated()

    def current(self, p):
        """设备上的 p 确实是现在的代码装的。"""
        from .patch import code_digest
        marker = Path(self._checkpoint_dir(), p.id)
        return marker.is_file() and marker.read_text() == f"{self._marker_version(p)}|code={code_digest(p)}"

    def _rootfs_behind(self):
        """设备上有没有不是现在的代码装的 rootfs 补丁。以前留下的断点（kept、没带代码指纹）说不准，也算有。"""
        return any(not self.current(p) for p in self.sel.get("rootfs", []) if p.role in ("overlay", "finalize"))

    def _keep_deployed(self, raw):
        """设备上还有旧代码装的文件（改了代码还没 patch-rootfs，或只跑完一部分）：把上一份启动包的 cdhash 也留着，
        否则旧的系统库、驱动不被信任，整机进不了系统。都更新完后再 build，就只剩现在这份。
        在线更新还能退回时，更新之前那份也一直留着：退回以后不 build 就重启，旧文件照样被信任。"""
        from .online import ROLLBACK_TC
        sources = [(self.ctx.wk(ROLLBACK_TC), "在线更新可以退回：更新之前")]
        if self._rootfs_behind():
            sources.append((self.ctx.wk("boot_TC.img4"), "设备上的 rootfs 补丁还没更新到现在的代码：上一份启动包"))
        merged, added = Path(raw).read_bytes(), 0
        for old, why in sources:
            if not os.path.isfile(old):
                continue
            previous = self.ctx.wk("trustcache.previous.raw")
            run([self.ctx.tool("img4"), "-i", old, "-o", previous])
            merged, kept = TrustCache.keep(merged, Path(previous).read_bytes())
            os.remove(previous)
            if kept:
                log.log(f"  {why}信任的 {kept} 个文件继续信任")
            added += kept
        if not added:
            return raw
        output = Path(self.ctx.wk("trustcache.merged.raw"))
        output.write_bytes(merged)
        return str(output)

    def _marker_version(self, p):
        """断点标记的内容：补丁的 checkpoint_version，声明了开关（Patch.settings）的再带上开关的当前值，
        开关一变（slots set --setting 或改 ports）重跑 patch-rootfs 时这个补丁就不再按断点跳过。
        没声明开关的补丁标记内容与以前相同，已有断点照常生效。"""
        version = str(getattr(p, "checkpoint_version", ""))
        if not getattr(p, "settings", None):
            return version
        from .patch import setting_values
        return version + "|settings=" + json.dumps(setting_values(p, self.ctx.t), sort_keys=True)

    def _rootfs_settings(self):
        """选中的 rootfs 补丁声明的开关及当前值（TrustCache 收的 cdhash 随这些开关变）。没有就是空。"""
        from .patch import setting_values
        values = {}
        for p in self.sel.get("rootfs", []):
            if getattr(p, "settings", None):
                values.update(setting_values(p, self.ctx.t))
        return values

    # ============================ build ==============================
    def build(self, parts_ready=False):
        """构建五个启动组件 → workdir/boot_*.img4。parts_ready：除 TrustCache 外已由并行构建完成。"""
        self._jailbreak_guard("build")
        w = self.ctx.wk
        if not parts_ready:
            self._fetch()
            self._bind_build_volumes()
            log.log(f"构建启动组件 → {self.ctx.work}")
            self._build_parts()
        self._build_tc(w("boot_TC.img4"))
        log.log("五个组件构建完成：")
        for n in ("boot_iBSS", "boot_iBEC", "boot_DT", "boot_TC", "boot_KC"):
            f = w(n + ".img4")
            log.log(f"  {n}.img4  {os.path.getsize(f) if os.path.exists(f) else '缺'}")
        self._write_manifest()
        self.ctx.close_source_mounts()
        return self.ctx.work

    COMPONENTS = ("iBSS", "iBEC", "DT", "KC", "TC", "logo")

    def _component_inputs(self):
        """每个启动组件真正依赖的输入（指纹）。只有自己的输入变了才重建，不因别层补丁变化连带重建 KC。"""
        t = self.ctx.t
        ids = lambda layer: [p.id for p in self.sel.get(layer, [])]
        common = dict(target=t["name"], mounts=t["mounts"], data_protection=t.get("data_protection", "encrypted"),
                      mode=selected_mode(t) if ios_major(t) >= 15 else None)
        raw = {"iBSS": dict(target=t["name"], ibss=ids("ibss")), "logo": dict(target=t["name"]),
               "iBEC": dict(target=t["name"], bootargs=t["bootargs"], root_part=t.get("root_part"), ibec=ids("ibec")),
               "DT": dict(common, dt=ids("dt")), "KC": dict(common, kc=ids("kc")),
               "TC": dict(common, rootfs=ids("rootfs"))}
        if bootlogo.enabled(t):
            # 只在开着时加键：换图或开关都会重建 logo 组件
            art = Path(bootlogo.art_path(t["device"]["id"], self._logo_rotated()))
            raw["logo"]["art"] = hashlib.sha256(art.read_bytes()).hexdigest()
        settings = self._rootfs_settings()
        if settings:
            # 开关决定层里装不装某些 Mach-O（温控、亮度代理…），TrustCache 要跟着重建；
            # 没有开关的目标不加这个键，指纹与以前相同
            raw["TC"]["settings"] = settings
        # 全部组件都用 -M IM4M 签名：ticket 换了（刷机后 extract-im4m）就得重签
        ticket = self._im4m_digest()
        return {name: hashlib.sha256(json.dumps(dict(value, im4m=ticket), sort_keys=True).encode()).hexdigest()[:16]
                for name, value in raw.items()}

    def _im4m_digest(self):
        if not self.ctx.im4m_is_fresh():
            return None
        with open(self.ctx.im4m(), "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()[:16]

    def _component_file(self, name):
        return self.ctx.wk(f"boot_{name}.img4")

    def _recorded_inputs(self, current):
        """boot.json 里各组件构建时的输入指纹。旧 boot.json 没有指纹时按整体布局判断一次。"""
        path = Path(self.ctx.wk("boot.json"))
        recorded = json.loads(path.read_text()).get("inputs") if path.is_file() else {}
        if recorded is None:
            recorded = current if self._boot_matches_layout() else {}
        return dict(recorded)

    def _trustcache_outdated(self):
        """设备上的 rootfs 文件要变了：已有启动包的 TrustCache 作废，下次 boot 只重建它（内核等照旧复用）。"""
        path = Path(self.ctx.wk("boot.json"))
        if path.is_file():
            inputs = dict(self._recorded_inputs(self._component_inputs()), TC=None)
            path.write_text(json.dumps(dict(json.loads(path.read_text()), inputs=inputs), indent=2) + "\n")

    def _stale_components(self):
        """输入变了或文件缺失的组件。"""
        current = self._component_inputs()
        recorded = self._recorded_inputs(current)
        return [n for n in self.COMPONENTS
                if not os.path.exists(self._component_file(n)) or recorded.get(n) != current[n]]

    def _write_manifest(self, built=COMPONENTS):
        """built：这次重建了的组件；其余的指纹保持原样，过期的仍算过期。"""
        current = self._component_inputs()
        inputs = {**self._recorded_inputs(current), **{n: current[n] for n in built}}
        path = Path(self.ctx.wk("boot.json"))
        old = json.loads(path.read_text()) if path.is_file() else {}
        manifest = dict(target=self.ctx.t["name"], version=self.ctx.t.get("os_version", "13.7"),
                        mounts=self.ctx.t["mounts"], bootargs=self.ctx.t["bootargs"],
                        data_protection=self.ctx.t.get("data_protection", "encrypted"),
                        patches={**old.get("patches", {}), **self.ctx.patch_reports},
                        selection={layer: [p.id for p in patches] for layer, patches in self.sel.items()},
                        inputs=inputs)
        if ios_major(self.ctx.t) >= 15:
            manifest["jailbreak_mode"] = selected_mode(self.ctx.t)
        path.write_text(json.dumps(manifest, indent=2) + "\n")

    def _refresh_components(self, stale):
        """只重建 stale 里的组件，其余原样复用。"""
        log.log(f"重建启动组件：{', '.join(stale)}（其余复用）")
        self._bind_build_volumes()
        builders = {"iBSS": self._build_ibss, "iBEC": self._build_ibec, "DT": self._build_dt,
                    "KC": self._build_kc, "TC": self._build_tc, "logo": self._build_logo}
        for name in self.COMPONENTS:
            if name in stale:
                builders[name](self._component_file(name))
        self._write_manifest(stale)
        self.ctx.close_source_mounts()

    def _bind_build_volumes(self):
        if self.ctx.installation:
            bind_volumes(self.ctx, self.ctx.t["mounts"]["system_b"], self.ctx.t["mounts"]["data_b"])

    def _build_parts(self):
        """不依赖 rootfs 的启动组件。TrustCache 要 patch-rootfs 产出的 cdhash，不在这里。"""
        w = self.ctx.wk
        self._build_ibss(w("boot_iBSS.img4"))
        self._build_ibec(w("boot_iBEC.img4"))
        self._build_dt(w("boot_DT.img4"))
        self._build_kc(w("boot_KC.img4"))
        self._build_logo(w("boot_logo.img4"))

    def _install_with_parts(self):
        """rootfs、patch-rootfs 与 _build_parts 并行（两边都要好几分钟）；rootfs.kernelcache 排在最后，等 KC。"""
        self._bind_build_volumes()
        log.log(f"后台构建启动组件（TrustCache 除外）→ {self.ctx.work}")
        self.ctx.hold_source_mounts += 1
        pool = ThreadPoolExecutor(max_workers=1)
        self._parts = pool.submit(self._build_parts)
        try:
            log.stage("rootfs")
            self.rootfs()
            log.stage("patch-rootfs")
            self.patch_rootfs()
            self._parts.result()
        finally:
            pool.shutdown(wait=True)
            self._parts = None
            self.ctx.hold_source_mounts -= 1
            self.ctx.close_source_mounts()

    def _build_logo(self, out):
        build_logo(self.ctx, out, self._logo_rotated())

    def _logo_rotated(self):
        """macOS 用横版图，按正着看的方向给 iBEC：ibec.video_rotation 让 iBoot 画的时候转到面板方向。"""
        return self.ctx.t.get("userland") == "mac"

    def _build_ibss(self, out):
        log.log("iBSS…")
        source = self.ctx.donor("ibss_src")
        for patch in self.sel.get("ibss", []):
            log.log(f"  ibss transform: {patch.id}")
            source = patch.apply(self.ctx, source)
        self.t.img4_sign(source, out, "ibss")

    def _build_ibec(self, out):
        log.log("iBEC（iBoot64Patcher boot-args + kairos root-matching + 签名）…")
        patched = self.ctx.wk("iBEC.patched")
        kaired = self.ctx.wk("iBEC.kairos")
        source = self.ctx.donor("ibec_dec")
        for patch in self.sel.get("ibec", []):
            log.log(f"  ibec transform: {patch.id}")
            source = patch.apply(self.ctx, source)
        self.t.iboot_patch(source, patched, self.ctx.t["bootargs"])
        self.t.kairos(patched, kaired, self.ctx.t["root_part"])
        self.t.img4_sign(kaired, out, "ibec")
        self._prune([patched, kaired])

    def _build_dt(self, out):
        log.log("DeviceTree（选挂 dt patch + 签名 rdtr）…")
        dt = self.sel.get("dt", [])
        base = next((p for p in dt if p.role == "base"), None)
        if base is None:
            log.die("未选中 dt base（清单 bases['dt']）")
        art = base.apply(self.ctx)
        arts = [art]
        for p in dt:
            if p.role == "transform":
                log.log(f"  dt transform: {p.id}")
                art = p.apply(self.ctx, art)
                arts.append(art)
        self.t.img4_sign(art, out, "rdtr")
        self._prune(arts)

    def _build_tc(self, out):
        log.log("TrustCache…")
        daemon_dir = self.ctx.t.get("launchd_daemon_dir")
        if self.ctx.t.get("full_trustcache"):
            raw = self._keep_deployed(TrustCache(self.ctx).build_full())
            self.t.img4_wrap_tc(raw, out)
        elif daemon_dir:
            res = TrustCache(self.ctx).build_launchd_cache(self.ctx.req(daemon_dir))
            self.t.img4_wrap_tc(res["raw"], out)
        else:
            # 原版静态 TC：img4 原样签 rtsc
            run([self.ctx.tool("img4"), "-i", self.ctx.donor("trustcache"),
                 "-o", out, "-M", self.ctx.im4m(), "-T", "rtsc"])

    def _build_kc(self, out):
        log.log("KernelCache（选挂 kc patch + mkcomplzss + watchtower + 签名 rkrn）…")
        kc = self.sel.get("kc", [])
        base = next((p for p in kc if p.role == "base"), None)
        if base is None:
            log.die("未选中 kc base（清单 bases['kc']）")
        raw = base.apply(self.ctx)
        arts = [raw]
        for p in kc:
            if p.role == "transform":
                log.log(f"→ {p.id}")
                raw = p.apply(self.ctx, raw)
                arts.append(raw)
        self._pack_kc(raw, out)
        self.ctx.hook("kernel_built", raw)
        w = self.ctx.wk
        self._prune(arts + [w("kc.full.lzss"), w("kc.roundtrip.raw"), w("kc.stamped.raw"), w("mkcomplzss")])

    # 构建成功后留下的：启动包、kc.lzss（patch-rootfs 复用）、16 移植的类表缓存、16 KC 步骤要核对的 DT
    PRUNE_KEEP = {"kc.lzss", "DeviceTree.jsonc"}

    def _prune(self, paths):
        """删掉构建中间件：每步产物所在的工作目录顶层项（16 的步骤子目录整个删）。失败的构建走不到这里。"""
        work = Path(self.ctx.work).resolve()
        tops = set()
        for p in paths:
            try:
                rel = Path(p).resolve().relative_to(work)
            except ValueError:
                continue                    # 派生缓存等工作目录外的输入不动
            if rel.parts and rel.parts[0] not in self.PRUNE_KEEP and not rel.parts[0].startswith("boot_"):
                tops.add(work / rel.parts[0])
        for top in tops:
            if top.is_dir():
                shutil.rmtree(top)
            elif top.exists():
                top.unlink()

    def _final_kernel(self):
        """当前选择对应的 KC（complzss，即 kc.lzss）。启动包已按同一布局构建就复用，否则只构建 KC。"""
        lzss = self.ctx.wk("kc.lzss")
        if getattr(self, "_parts", None):
            log.log("等待后台 KC 构建…")
            self._parts.result()
            return lzss
        stale = self._stale_components()
        if not os.path.exists(lzss) or "KC" in stale:
            # 16 的 KC 移植步骤要核对本次 DT（工作目录 DeviceTree.jsonc）：单独跑 patch-rootfs 时
            # build 还没跑过，DT 缺失或过期就一起建（_refresh_components 按 DT→KC 顺序）
            self._refresh_components(["DT", "KC"] if "DT" in stale else ["KC"])
        return lzss

    def _pack_kc(self, raw, out):
        """raw 内核 → mkcomplzss → append_watchtower → img4 -R rkrn；roundtrip 校验。"""
        ref = self.ctx.donor("kernel")
        mklzss = self.ctx.wk("mkcomplzss")
        run(["cc", "-O2", "-I", self.ctx.local("tools/img4lib"),
             self.ctx.local("patches/lib/kernel/mkcomplzss.c"),
             self.ctx.local("tools/img4lib/lzss.c"), "-o", mklzss])
        append_wt = self.ctx.local("patches/lib/kernel/append_watchtower.py")
        lzss = self.ctx.wk("kc.lzss")
        full = self.ctx.wk("kc.full.lzss")
        stamped = self.ctx.wk("kc.stamped.raw")
        log.log("  内核版本串：" + kcversion.stamp(raw, stamped, self.ctx.t["device"].get("kernel_chip")))
        raw = stamped
        run([mklzss, raw, lzss])
        run([sys.executable, append_wt, ref, lzss, full])
        self.t.img4_sign_replace(ref, out, "rkrn", full)
        # roundtrip：解出的 raw 必须与输入一致
        rt = self.ctx.wk("kc.roundtrip.raw")
        self.t.img4_extract(out, rt)
        r = subprocess.run(["cmp", raw, rt], capture_output=True)
        if r.returncode != 0:
            log.die("KC roundtrip 校验失败：打包后解出与输入不一致")

    # ============================ boot ===============================
    def boot(self):
        self._jailbreak_guard("boot")
        w = self.ctx.wk
        imgs = {n: w(f"boot_{n}.img4") for n in ("iBSS", "iBEC", "DT", "TC", "KC")}
        self._reboot_if_auto_dfu()      # 先让设备回 DFU，与构建重叠
        stale = self._stale_components()
        if stale:
            self._refresh_components(stale)
        imgs["logo"] = w("boot_logo.img4")
        self.rd.dfu_ensure()
        self._identity_guard()
        send_chain(self.ctx, imgs, self.ctx.t.get("os_version", "13.7"))

    def _reboot_if_auto_dfu(self):
        """设备还在 ramdisk、LLB 位置是 logo（开机默认进 DFU）：直接重启，设备自己回到 DFU，不用手动按键。"""
        q = run([self.ctx.tool("irecovery"), "-q"], check=False, timeout=10).stdout or b""
        if b"MODE: DFU" in q or not self.rd.ready():
            return
        from .llb import Llb
        kind, _ = Llb(self.ctx, self.rd).current()
        if kind != "logo":
            log.log("设备在 ramdisk，LLB 是原版（开机进 iOS 12）：需要手动进 DFU")
            return
        log.log("LLB 已设为开机默认进 DFU：重启设备，等它回到 DFU…")
        # 后台延迟重启，让这条 SSH 先正常返回
        self.rd.sh("( /bin/sleep 1; /sbin/reboot ) >/dev/null 2>&1 &", check=False, timeout=20)

    def _apply_llb_mode(self):
        """端到端 --llb：设备还在 ramdisk 时设置开机方式。"""
        from .llb import Llb
        self.rd.ensure()
        llb = Llb(self.ctx, self.rd)
        if self.ctx.llb_mode == "dfu":
            llb.dfu()
        else:
            llb.restore()

    def _boot_matches_layout(self):
        if not self.ctx.installation:
            return True
        path = Path(self.ctx.wk("boot.json"))
        if not path.is_file():
            return False
        boot = json.loads(path.read_text())
        selection = {layer: [p.id for p in patches] for layer, patches in self.sel.items()}
        return (boot["target"] == self.ctx.t["name"]
                and boot["mounts"] == self.ctx.t["mounts"]
                and boot.get("data_protection", "encrypted") == self.ctx.t.get("data_protection", "encrypted")
                and boot["bootargs"] == self.ctx.t["bootargs"]
                and boot["selection"] == selection
                and (ios_major(self.ctx.t) < 15 or manifest_mode(boot) == selected_mode(self.ctx.t)))

    def _identity_guard(self):
        if not self.identity_check:
            return
        q = run([self.ctx.tool("irecovery"), "-q"], check=False, timeout=10).stdout or b""
        q = q.decode(errors="replace")
        dev = self.ctx.t["device"]
        model = dev["model"]
        if f"MODEL: {model}" not in q and model not in q.lower():
            log.die(f"连接的设备不是 {model}（irecovery -q 未匹配）。加 --no-identity-check 跳过。")

    def _ensure_iboot(self):
        """解密要求设备处于 DFU，进 ramdisk 后就无法补做，缺文件时必须在此之前完成。"""
        from .patch import Patch
        needs_device = any(type(p).prepare is not Patch.prepare for p in self.sel.get("ibec", []))
        if all(firmware.iboot_path(self.ctx, key).exists() for key in firmware.IBOOT) and not needs_device:
            return      # 已解密、iBEC 补丁也没有要设备配合的准备：不需要 DFU（设备可能已在 ramdisk 里，识别分区先于安装）
        if self.rd.ready():
            log.die("安装前还有准备要在 DFU 里做（解密原机 iBSS/iBEC），设备现在在 ramdisk 里：进 DFU 后重跑")
        self.rd.dfu_ensure()
        for key in firmware.IBOOT:
            self.ctx.derived(key)
        for patch in self.sel.get("ibec", []):
            patch.prepare(self.ctx)

    def all(self):
        """从头端到端：init（donor/派生输入、解密 iBSS/iBEC）→ 进 ramdisk → 重提 IM4M → 安装 → 构建 → 启动。"""
        self._jailbreak_guard("all")
        self.ctx.hook("before_stage", "all")
        stages = [("init", self.init), ("ramdisk", self.ramdisk),
                  ("extract-im4m", self.extract_im4m), ("volumes", self.volumes)]
        stages += [(None, self._install_with_parts),
                   ("build", lambda: self.build(parts_ready=True))]
        stages.append(("boot", self.boot))
        self.done_stages = []        # 已完成的阶段：只有最后的启动失败时，refract.py 仍据此记下已装/启动包
        for name, run_stage in stages:
            if name == "boot" and self.ctx.llb_mode:
                self._apply_llb_mode()
            if name:
                log.stage(name)
            run_stage()
            self.done_stages.append(name or "install")


def build_logo(ctx, out, rotated=False):
    """开机 logo：开了 refract_boot_logo 用 core/boot_art 里本机型的全屏图；否则用原机 IPSW 里本机型（BuildManifest DeviceClass）的 AppleLogo，用本机 IM4M 签（APTicket 里有它的摘要）。
    iBEC 起来后显示，填上进内核之前的黑屏。"""
    if bootlogo.enabled(ctx.t):
        raw = ctx.wk("refract.ibootim")
        Path(raw).write_bytes(bootlogo.encode(*bootlogo.png_pixels(
            bootlogo.art_path(ctx.t["device"]["id"], rotated))))
        run([ctx.tool("img4"), "-i", raw, "-A", "-T", "logo", "-o", out, "-M", ctx.im4m()])
        return
    src = ctx.wk("applelogo.im4p")
    with zipfile.ZipFile(ctx.ipsw_input(ctx.native)) as archive:
        manifest = plistlib.loads(archive.read("BuildManifest.plist"))
        identity = next(i for i in manifest["BuildIdentities"]
                        if i["Info"].get("DeviceClass") == ctx.t["device"]["model"])
        Path(src).write_bytes(archive.read(identity["Manifest"]["AppleLogo"]["Info"]["Path"]))
    run([ctx.tool("img4"), "-i", src, "-o", out, "-M", ctx.im4m()])


def send_chain(ctx, imgs, os_version):
    """设备在 DFU：gaster pwn → iBSS → iBEC → DeviceTree → TrustCache → KernelCache → bootx。"""
    import time
    irec = ctx.tool("irecovery")
    from . import generation, target
    others = target.running()                   # 同时插着的、正常开机的别的设备
    for attempt in range(3):
        try:
            _send_chain_once(ctx, imgs, os_version, irec)
        except generation.IBootLost as e:
            # iBoot panic：设备自己回 DFU，从 pwn 开始重发
            if attempt == 2 or not wait_mode(irec, "DFU", 30):
                log.die(f"{e}，设备没回到 DFU")
            log.log(f"{e}（多为 iBoot panic），设备已回 DFU，从头重发启动链…")
            continue
        # iBoot panic / 启动链没接上（含 KernelCache 传一半断开）时设备几秒内回到 DFU（LLB=dfu）：
        # 看 30 秒，回来了就重发；最后一次也要看，三次都回 DFU 就报错，不让调用方空等开机。
        # 系统把 USB 带起来了就不用再等。设备不在 DFU 时 irecovery -q 会等到超时，所以按截止时间算
        deadline = time.time() + 30
        while time.time() < deadline:
            time.sleep(1)
            now = target.running()
            if now is not None and now > (others or 0):
                log.log("设备已启动。")
                return
            if _in_dfu(irec):
                log.log("设备回到 DFU（iBoot panic 或启动链未生效），重发启动链…")
                break
        else:
            return
    log.die("启动链连发 3 次设备都回到 DFU，启动失败")


def _in_dfu(irec):
    """不在 DFU 时 irecovery -q 会一直等设备，超时即视为不在。"""
    import subprocess
    try:
        return b"MODE: DFU" in (run([irec, "-q"], check=False, timeout=5).stdout or b"")
    except subprocess.TimeoutExpired:
        return False


def _send_chain_once(ctx, imgs, os_version, irec):
    import time
    # irecovery 的输出一律收进管道：进度直通终端/日志管道时 KC 偶发只传到 2.4% 就断（手动收输出则稳定）
    gaster = ctx.tool("gaster")
    log.step(1, 7, "准备 DFU（gaster pwn/reset）")
    q = run([irec, "-q"], check=False, timeout=10).stdout or b""
    if b"PWND" not in q:
        run([gaster, "pwn"], capture=False)
    run([gaster, "reset"], capture=False, check=False); wait_mode(irec, "DFU", 10)
    log.step(2, 7, "发送 iBSS"); run([irec, "-f", imgs["iBSS"]]); time.sleep(1); wait_mode(irec, "DFU", 10)
    log.step(3, 7, "发送 iBEC"); run([irec, "-f", imgs["iBEC"]])
    # iBEC 初始化完 USB 前就往里传（logo/DT/KC）偶尔会让它复位回 DFU：等到它以 Recovery 模式应答再发
    wait_mode(irec, "Recovery", 20)
    from . import generation
    if generation.ensure(ctx, irec):
        log.die("这台设备刷过机（NVRAM 里的标记已换新），启动包是按旧 ticket 签的：先进 ramdisk 重新 extract-im4m、安装")
    if getattr(ctx, "generation_switched", False):
        log.die("设备代次已切换（连的是另一台同型号设备？），启动包与系统记录属于原来那一代：确认设备后重新运行")
    if imgs.get("logo") and os.path.exists(imgs["logo"]):
        # iBEC：setpicture optmask，地址/大小缺省即刚上传的这张。0x1 刷新屏幕，0x4 按 restore 图处理：
        # 只有带 0x4 时 iBoot 才按设备颜色策略反色（白色机器白底黑苹果），bgcolor 管不到不透明的 logo 图。
        log.log("显示开机 logo")
        run([irec, "-f", imgs["logo"]], check=False)
        # 彩色的 Refract 图不能按颜色策略反色
        run([irec, "-c", "setpicture 0x1" if bootlogo.enabled(ctx.t) else "setpicture 0x5"], check=False)
    log.step(4, 7, "发送 DeviceTree")
    run([irec, "-f", imgs["DT"]]); run([irec, "-c", "devicetree"]); wait_mode(irec, "Recovery", 10)
    log.step(5, 7, "发送 TrustCache")
    run([irec, "-f", imgs["TC"]]); run([irec, "-c", "firmware"]); wait_mode(irec, "Recovery", 10)
    log.step(6, 7, "发送 KernelCache"); run([irec, "-f", imgs["KC"]])
    log.step(7, 7, f"启动 {'macOS' if ctx.t.get('userland') == 'mac' else 'iOS'} {os_version}（bootx）")
    run([irec, "-c", "bootx"])
    log.log("启动链已发完，等设备起来（掉回 DFU 会自动重发，最多等 30 秒）…")
