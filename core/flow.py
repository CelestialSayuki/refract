"""共享构建、安装和启动管线。"""
import os
import subprocess
import sys
import json
import hashlib
import zipfile
from pathlib import Path

from . import log
from .context import Context, REPO, STATE_DIR
from .ramdisk import Ramdisk
from .apfs import Apfs
from .tools import Tools, run
from .trustcache import TrustCache
from .installation import IndependentInstallation, bind_volumes, restore_layout
from .volume_inventory import inventory, print_inventory
from .jailbreak_mode import ios_major, selected_mode, manifest_mode, require_backend


class Flow:
    def __init__(self, ctx, selection, allow_manual=False, identity_check=True):
        self.ctx = ctx
        self.sel = selection
        self.t = ctx.tools = Tools(ctx)
        self.rd = Ramdisk(ctx)
        self.allow_manual = allow_manual
        self.identity_check = identity_check
        if ctx.slot:
            # 系统记录给出卷号与卷名，独立卷流程接管（见 core/slots.py）
            ctx.t["volumes"] = {**ctx.t.get("volumes", {}), "mode": "independent",
                                "names": dict(ctx.slot["names"]), "min_slice": 1}
            restore_layout(ctx)
            bind_volumes(ctx, ctx.slot["system"], ctx.slot["data"])
            ctx.installation = IndependentInstallation(ctx)

    def _jailbreak_guard(self, stage):
        try:
            require_backend(self.ctx.t, stage, dry_run=self.ctx.dry_run,
                            palera1n_active=any(p.id == "kc.palera1n" for p in self.sel.get("kc", ())))
        except ValueError as exc:
            log.die(str(exc))

    def close(self):
        if self.ctx.installation and self.ctx.installation.mounted:
            self.ctx.installation.close()
        self.ctx.close_source_mounts()
        self.rd.close()

    # ============================ init ===============================
    def init(self):
        """进 ramdisk 前补齐：donor、IPSW 派生输入、SSH ramdisk、解密 iBSS/iBEC。已有的直接跳过。"""
        if self.ctx.dry_run:
            log.log("dry-run：跳过 donor 与派生输入准备。")
            return
        sys.path.insert(0, os.path.join(REPO, "tools"))
        try:
            import setup
        finally:
            sys.path.pop(0)
        # checkra1n 只给 13/14 用；15 只有 rootful 借用它的 dropbear/bash
        setup.ensure_donors(checkra1n=ios_major(self.ctx.t) < 15 or selected_mode(self.ctx.t) == "rootful")
        self.ctx.ensure_derived()
        if ios_major(self.ctx.t) >= 15:
            # rootless/rootful 用到的固定上游包（bootstrap、Sileo…），已有且哈希对得上的跳过
            from patches.shared.impl.rootfs.palera1n_upstream import artifacts
            log.log("补齐 iOS 15 越狱上游包…")
            artifacts.fetch()
        self._ensure_sshramdisk()
        self._ensure_iboot()
        log.log("donor 与派生输入已就绪。")

    SSHRAMDISK_FILES = ("iBSS", "iBEC", "ramdisk", "devicetree", "trustcache", "kernelcache")

    def _ensure_sshramdisk(self):
        """缺 SSH ramdisk 时用 SSHRD_Script 生成（脚本会读取机型并等待设备进入 DFU）。"""
        rd = os.path.join(REPO, self.ctx.t["ramdisk_dir"])      # 不存在正是要生成的情况
        if all(os.path.exists(os.path.join(rd, f"{name}.img4")) for name in self.SSHRAMDISK_FILES):
            return
        log.log("生成 iOS 12.5.8 SSH ramdisk（需要设备处于 DFU）…")
        subprocess.run(["bash", "sshrd.sh", "12.5.8"], cwd=os.path.dirname(rd), check=True)

    # ============================ ramdisk ============================
    def ramdisk(self):
        if self.ctx.dry_run:
            log.log("进入 iOS12.5.8 SSH ramdisk…")
            log.log("dry-run：跳过设备发送。")
            return
        # 识别分区要先进 ramdisk；之后的阶段（含端到端）直接沿用正在运行的 ramdisk。
        if self.rd.ready():
            log.log("ramdisk 已在运行（SSH 已连通），跳过引导。")
            return
        self.init()     # 进 ramdisk 之后就没有 DFU 了，需要 DFU 的准备全在这里做完
        log.log("进入 iOS12.5.8 SSH ramdisk…")
        self.rd.boot()

    def _need_ramdisk(self):
        if self.ctx.dry_run:
            return
        self.rd.ensure()
        if self.ctx.slot:
            # 安装会清空分区：先确认连接的设备就是记录里的那台。
            from .slots_cli import bind_identity
            from .slots import SlotError
            try:
                bind_identity(self.rd)
            except SlotError as exc:
                log.die(str(exc))
            self._refresh_donor()

    def _refresh_donor(self):
        """快照里有每次刷机都会变的个性化文件（SEP 固件、基带票据）。设备刷过机后旧快照不能用，
        iOS 12 还在时比对一次，不一致就从 s1 重新生成。每次运行只查一次。"""
        donor = getattr(self.ctx, "donor_dir", None)
        if not donor or getattr(self.ctx, "_donor_checked", False):
            return
        from . import donors
        from .slots_cli import SOURCE_BUILD
        try:
            donors.refresh_if_stale(self.rd, self.ctx.t["mounts"].get("system12", 1), donor,
                                    os.path.basename(donor), SOURCE_BUILD)
        except donors.DonorError as exc:
            log.die(f"donor 快照更新失败：{exc}")
        self.ctx._donor_checked = True

    def _slot_prepare_volumes(self):
        """全新安装的卷准备：Data 删卷重建（--keep-data 时保留），缺的卷按记录的号新建，清空 System。

        加密 Data 的卷密钥由 systembag 保护，只清空文件再建新 systembag，旧卷密钥就解不开了，所以删卷重建。
        设备上已有的卷，名字必须是这个系统的（s1 原机 System 除外，由 donor 门禁把关），否则一律不碰。
        每清空一个分区就记一次：中途失败时，记录不会再说它还是原内容。
        """
        from .installation import volume_name
        from .slots_device import delete_slice, ensure_slot_volumes, wipe_slice
        from . import slots
        from .slots_cli import STATE_PATH
        slot = self.ctx.slot

        def mark(number):
            slots.mutate(STATE_PATH, lambda s: slots.mark_formatted(s, number))

        present = {v[0]: v for v in Apfs(self.ctx).volumes()}
        for index, kind in ((slot["system"], "system"), (slot["data"], "data")):
            if index in present and index != 1 and volume_name(present[index]) != slot["names"][kind]:
                log.die(f"s{index} 上的卷是 {volume_name(present[index])}，不是 {slot['names'][kind]}；拒绝使用")
        keep = getattr(self.ctx, "keep_data", False)
        if slot["data"] in present and not keep:
            delete_slice(self.ctx, self.rd, slot["data"])
            mark(slot["data"])
        created = ensure_slot_volumes(self.ctx, self.rd)
        if created and self.ctx.t.get("version") == "ios15":
            # 15 的 Data 初始化只在这里新建的卷上创建 systembag（keybag_boot.init_data 核对分区号与 UUID）
            self.ctx._ios15_new_data = {"slice": created[0], "uuid": created[1]}
        if slot["system"] in present:
            wipe_slice(self.ctx, self.rd, slot["system"], encrypted=False)
        mark(slot["system"])
        if keep:
            log.warn(f"--keep-data：保留 s{slot['data']} 的原数据（实验性，未在设备上验证）")

    def status(self):
        if self.ctx.dry_run:
            log.log("dry-run：跳过读取卷信息。")
            return
        self._need_ramdisk()
        print_inventory(inventory(self.ctx, self.rd))

    # ============================ extract-im4m =======================
    def extract_im4m(self):
        """刷机后重提本机 IM4M（APTicket）：从 LLB 位置（/dev/disk2）里的 img4 取出 → state/IM4M.bin，
        读到原版 LLB 时顺带更新 state/llb/<ECID>/llb.img4 备份。

        ⚠ 刷机后 onboard APTicket 变化；所有启动组件用 -M 签名，必须先跑本步产出本地新件，
          否则 build 无法签名。
        """
        if self.ctx.dry_run:
            log.log("dry-run：跳过重提 IM4M。")
            return None
        self._need_ramdisk()
        from .llb import Llb
        return Llb(self.ctx, self.rd).extract_im4m()

    # ============================ volumes ============================
    def volumes(self):
        self._jailbreak_guard("volumes")
        if self.ctx.dry_run:
            log.log("dry-run：跳过创建卷。")
            return
        self._need_ramdisk()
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
        if self.ctx.t.get("version") == "ios15" and not self.ctx.dry_run:
            from patches.ios15.impl.rootfs.system_policy import require_selection
            require_selection(self.ctx)
        self._need_ramdisk()
        self._clear_checkpoints()
        try:
            if not self.ctx.dry_run:
                self.ctx.installation.prepare()
            self._run_patches(["stream"])
        finally:
            if self.ctx.installation:
                self.ctx.installation.close()
            self.ctx.close_source_mounts()

    # ============================ patch-rootfs =======================
    def patch_rootfs(self):
        self._jailbreak_guard("patch-rootfs")
        if self.ctx.t.get("version") == "ios15" and not self.ctx.dry_run:
            from patches.ios15.impl.rootfs.system_policy import require_selection
            require_selection(self.ctx)
        self._need_ramdisk()
        try:
            if not self.ctx.dry_run:
                self.ctx.installation.prepare()
                if self.ctx.t.get("version") == "ios15":
                    from patches.ios15.impl.rootfs.system_policy import before_system_write
                    before_system_write(self.ctx)
                self.ctx.installation.mount_system()
            self._run_patches(["overlay", "finalize"])
            if self.ctx.slot and not self.ctx.dry_run:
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
        finally:
            if self.ctx.installation:
                self.ctx.installation.close()
            self.ctx.close_source_mounts()

    def install(self):
        self._jailbreak_guard("install")
        if self.ctx.t.get("version") == "ios15" and not self.ctx.dry_run:
            from patches.ios15.impl.rootfs.system_policy import require_selection
            require_selection(self.ctx)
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
        标记由 volumes / rootfs 阶段清空，避免设备被重建后误跳。
        """
        ran = skipped = 0
        resumable = "stream" not in roles
        ckpt = self._checkpoint_dir()
        if not self.ctx.dry_run:
            os.makedirs(ckpt, exist_ok=True)
        for p in self.sel.get("rootfs", []):
            if p.role not in roles:
                continue
            if p.manual and not self.allow_manual:
                log.warn(f"跳过 manual patch {p.id}（加 --allow-manual 才执行）；{p.note}")
                continue
            marker = os.path.join(ckpt, p.id)
            marker_version = str(getattr(p, "checkpoint_version", ""))
            if resumable and os.path.exists(marker) and not self.ctx.dry_run:
                if Path(marker).read_text() == marker_version:
                    log.log(f"✓ {p.id} 已完成（断点），跳过")
                    skipped += 1
                    continue
            log.log(f"→ {p.id}  ({p.note})")
            if self.ctx.dry_run:
                continue
            p.apply(self.ctx)
            if resumable:
                Path(marker).write_text(marker_version)
            ran += 1
        log.log(f"rootfs {roles} 完成，执行 {ran} 个 patch，断点跳过 {skipped} 个。")

    # ============================ build ==============================
    def build(self):
        """构建五个启动组件 → workdir/boot_*.img4。"""
        self._jailbreak_guard("build")
        if self.ctx.installation and not self.ctx.dry_run:
            bind_volumes(self.ctx, self.ctx.t["mounts"]["system_b"], self.ctx.t["mounts"]["data_b"])
        w = self.ctx.wk
        log.log(f"构建启动组件 → {self.ctx.work}")
        self._build_ibss(w("boot_iBSS.img4"))
        self._build_ibec(w("boot_iBEC.img4"))
        self._build_dt(w("boot_DT.img4"))
        self._build_tc(w("boot_TC.img4"))
        self._build_kc(w("boot_KC.img4"))
        self._build_logo(w("boot_logo.img4"))
        log.log("五个组件构建完成：")
        for n in ("boot_iBSS", "boot_iBEC", "boot_DT", "boot_TC", "boot_KC"):
            f = w(n + ".img4")
            log.log(f"  {n}.img4  {os.path.getsize(f) if os.path.exists(f) else '缺'}")
        if not self.ctx.dry_run:
            manifest = dict(target=self.ctx.t["name"], version=self.ctx.t.get("os_version", "13.7"),
                            mounts=self.ctx.t["mounts"], bootargs=self.ctx.t["bootargs"],
                            data_protection=self.ctx.t.get("data_protection", "encrypted"),
                            patches=self.ctx.patch_reports,
                            selection={layer: [p.id for p in patches] for layer, patches in self.sel.items()})
            if ios_major(self.ctx.t) >= 15:
                manifest["jailbreak_mode"] = selected_mode(self.ctx.t)
            if self.ctx.t.get("version") == "ios15":
                manifest.update(build=self.ctx.t["build"],
                    outputs={name + ".img4": hashlib.sha256(Path(w(name + ".img4")).read_bytes()).hexdigest()
                             for name in ("boot_iBSS", "boot_iBEC", "boot_DT", "boot_TC", "boot_KC")},
                    final_raw=self.ctx._ios15_final_kernel_artifact)
            Path(self.ctx.wk("boot.json")).write_text(json.dumps(manifest, indent=2) + "\n")
        self.ctx.close_source_mounts()
        return self.ctx.work

    def _build_logo(self, out):
        if not self.ctx.dry_run:
            build_logo(self.ctx, out)

    def _build_ibss(self, out):
        log.log("iBSS…")
        if self.ctx.dry_run:
            return
        self.t.img4_sign(self.ctx.donor("ibss_src"), out, "ibss")

    def _build_ibec(self, out):
        log.log("iBEC（iBoot64Patcher boot-args + kairos root-matching + 签名）…")
        if self.ctx.dry_run:
            return
        patched = self.ctx.wk("iBEC.patched")
        kaired = self.ctx.wk("iBEC.kairos")
        source = self.ctx.donor("ibec_dec")
        for patch in self.sel.get("ibec", []):
            log.log(f"  ibec transform: {patch.id}")
            source = patch.apply(self.ctx, source)
        self.t.iboot_patch(source, patched, self.ctx.t["bootargs"])
        self.t.kairos(patched, kaired, self.ctx.t["root_part"])
        self.t.img4_sign(kaired, out, "ibec")

    def _build_dt(self, out):
        log.log("DeviceTree（选挂 dt patch + 签名 rdtr）…")
        dt = self.sel.get("dt", [])
        base = next((p for p in dt if p.role == "base"), None)
        if base is None:
            log.die("未选中 dt base（清单 bases['dt']）")
        if self.ctx.dry_run:
            return
        art = base.apply(self.ctx)
        for p in dt:
            if p.role == "transform":
                log.log(f"  dt transform: {p.id}")
                art = p.apply(self.ctx, art)
        self.t.img4_sign(art, out, "rdtr")

    def _build_tc(self, out):
        log.log("TrustCache…")
        if self.ctx.dry_run:
            return
        daemon_dir = self.ctx.t.get("launchd_daemon_dir")
        if self.ctx.t.get("full_trustcache"):
            raw = TrustCache(self.ctx).build_full()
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
        if self.ctx.dry_run:
            return
        raw = base.apply(self.ctx)
        for p in kc:
            if p.role == "transform":
                log.log(f"  kc transform: {p.id}")
                raw = p.apply(self.ctx, raw)
        self._pack_kc(raw, out)
        if self.ctx.t.get("version") == "ios15":
            self.ctx._ios15_final_kernel_artifact = dict(path=str(raw),
                sha256=hashlib.sha256(Path(raw).read_bytes()).hexdigest())

    def _pack_kc(self, raw, out):
        """raw 内核 → mkcomplzss → append_watchtower → img4 -R rkrn；roundtrip 校验。"""
        ref = self.ctx.donor(self.ctx.t.get("kernel_ref", "j96_kernel"))
        mklzss = self.ctx.wk("mkcomplzss")
        run(["cc", "-O2", "-I", self.ctx.local("tools/img4lib"),
             self.ctx.local("patches/shared/impl/kc/chestnut/mkcomplzss.c"),
             self.ctx.local("tools/img4lib/lzss.c"), "-o", mklzss])
        append_wt = self.ctx.local("patches/shared/impl/kc/chestnut/append_watchtower.py")
        lzss = self.ctx.wk("kc.lzss")
        full = self.ctx.wk("kc.full.lzss")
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
        if not all(os.path.exists(p) for p in imgs.values()) or not self._boot_matches_layout():
            log.log("未找到已构建组件，先 build…")
            self.build()
        if self.ctx.dry_run:
            log.log("dry-run：跳过设备发送。")
            return
        imgs["logo"] = w("boot_logo.img4")
        if not os.path.exists(imgs["logo"]):
            self._build_logo(imgs["logo"])     # 加 logo 之前构建的启动包只补这一个

        self._reboot_if_auto_dfu()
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
        ecid = dev["ecid"]
        if f"MODEL: {model}" not in q and model not in q.lower():
            log.die(f"连接的设备不是 {model}（irecovery -q 未匹配）。加 --no-identity-check 跳过。")
        # ECID 比对（irecovery 大写十六进制，去掉前导 0 的形式可能不同，宽松包含判断）
        short = ecid.lower().replace("0x", "").lstrip("0")
        if short and short not in q.lower().replace("0x", ""):
            log.warn(f"ECID 未匹配清单 {ecid}；请确认是目标 N56。")

    def _ensure_iboot(self):
        """解密要求设备处于 DFU，进 ramdisk 后就无法补做，缺文件时必须在此之前完成。"""
        if self.ctx.dry_run:
            return
        derived = [os.path.normpath(os.path.join(self.ctx.derived_root, self.ctx.t["derived"][key]))
                   for key in ("ibss_src", "ibec_dec")]
        if all(os.path.exists(path) for path in derived) and not self.sel.get("ibec"):
            return      # 已解密：不需要 DFU（设备可能已在 ramdisk 里，识别分区先于安装）
        self.rd.dfu_ensure()
        self.ctx.derived("ibss_src")
        self.ctx.derived("ibec_dec")
        for patch in self.sel.get("ibec", []):
            patch.prepare(self.ctx)

    def all(self):
        """从头端到端：init（donor/派生输入、解密 iBSS/iBEC）→ 进 ramdisk → 重提 IM4M → 安装 → 构建 → 启动。"""
        self._jailbreak_guard("all")
        if self.ctx.t.get("version") == "ios15" and not self.ctx.dry_run:
            from patches.ios15.impl.rootfs.system_policy import require_selection
            require_selection(self.ctx)
        stages = [("init", self.init), ("ramdisk", self.ramdisk),
                  ("extract-im4m", self.extract_im4m), ("volumes", self.volumes)]
        # A new unsealed System15 must have a verified livefs-capable boot chain
        # before its first file copy. Other versions retain their known order.
        if self.ctx.t.get("version") == "ios15":
            stages += [("build", self.build), ("rootfs", self.rootfs),
                       ("patch-rootfs", self.patch_rootfs)]
        else:
            stages += [("rootfs", self.rootfs), ("patch-rootfs", self.patch_rootfs),
                       ("build", self.build)]
        stages.append(("boot", self.boot))
        for name, run_stage in stages:
            if name == "boot" and self.ctx.llb_mode and not self.ctx.dry_run:
                self._apply_llb_mode()
            log.stage(name)
            run_stage()


LOGO = "Firmware/all_flash/applelogo@3x~iphone.im4p"


def build_logo(ctx, out):
    """开机 logo：12.5.8 N56 IPSW 的 applelogo@3x，用本机 IM4M 签（APTicket 里有它的摘要）。
    iBEC 起来后显示，填上进内核之前的黑屏。"""
    src = ctx.wk("applelogo.im4p")
    with zipfile.ZipFile(ctx.ipsw_input("n56")) as archive:
        Path(src).write_bytes(archive.read(LOGO))
    run([ctx.tool("img4"), "-i", src, "-o", out, "-M", ctx.im4m()])


def send_chain(ctx, imgs, os_version):
    """设备在 DFU：gaster pwn → iBSS → iBEC → DeviceTree → TrustCache → KernelCache → bootx。"""
    import time
    irec = ctx.tool("irecovery")
    gaster = ctx.tool("gaster")
    log.step(1, 7, "准备 DFU（gaster pwn/reset）")
    q = run([irec, "-q"], check=False, timeout=10).stdout or b""
    if b"PWND" not in q:
        run([gaster, "pwn"], capture=False)
    run([gaster, "reset"], capture=False, check=False); time.sleep(1)
    log.step(2, 7, "发送 iBSS"); run([irec, "-f", imgs["iBSS"]], capture=False); time.sleep(3)
    log.step(3, 7, "发送 iBEC"); run([irec, "-f", imgs["iBEC"]], capture=False); time.sleep(3)
    if imgs.get("logo") and os.path.exists(imgs["logo"]):
        # iBEC：setpicture optmask，地址/大小缺省即刚上传的这张。0x1 刷新屏幕，0x4 按 restore 图处理：
        # 只有带 0x4 时 iBoot 才按设备颜色策略反色（白色机器白底黑苹果），bgcolor 管不到不透明的 logo 图。
        log.log("显示开机 logo")
        run([irec, "-f", imgs["logo"]], capture=False, check=False)
        run([irec, "-c", "setpicture 0x5"], capture=False, check=False)
    log.step(4, 7, "发送 DeviceTree")
    run([irec, "-f", imgs["DT"]], capture=False); run([irec, "-c", "devicetree"], capture=False); time.sleep(1)
    log.step(5, 7, "发送 TrustCache")
    run([irec, "-f", imgs["TC"]], capture=False); run([irec, "-c", "firmware"], capture=False); time.sleep(1)
    log.step(6, 7, "发送 KernelCache"); run([irec, "-f", imgs["KC"]], capture=False)
    log.step(7, 7, f"启动 iOS {os_version}（bootx）")
    run([irec, "-c", "bootx"], capture=False)
    log.log("启动链已全部发送，观察设备屏幕。")
