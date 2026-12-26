"""运行上下文：加载目标清单、解析路径、提供 SSH/工具/工作目录。

Context 是所有 patch 和阶段共享的句柄：
  - ctx.t         目标清单（dict，设备 × 系统合成，见 core/target.py）
  - ctx.src(rel)  本地 donor 目录下的绝对路径
  - ctx.tool(key) 工具二进制绝对路径
  - ctx.donor(k)  donor 源绝对路径
  - ctx.work/...  本次运行的工作目录(产物落这里，不碰证据源)
  - ctx.ssh(...)  ramdisk SSH（经 core.ramdisk 注入）
"""
import importlib
import threading
import hashlib
import json
import os
import plistlib
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

from ports.ipsw_sources import SOURCES
from . import log, target
from .codesign import ensure_path as ensure_codesign_path
from .host import tool_issue

# Linux 需要把本地 codesign shim 放到 PATH 前面；macOS 上是 no-op。
ensure_codesign_path()

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # 仓库根
IPSW_DIR = os.path.join(REPO, "ipsw")     # 自动下载或用户自己放的 IPSW，不进 Git
DERIVED_DIR = os.path.join(IPSW_DIR, "cache", "derived")   # 从 IPSW 生成的构建输入
STATE_DIR = target.state_dir()   # 当前设备的目录（SSH 密钥、sshramdisk…）；随刷机作废的状态在 target.generation_dir()


def load_target(name):
    """按名字（<设备>-<系统>，如 n56-ios16）合成目标清单，见 core/target.py。"""
    try:
        return target.load(name)
    except (ModuleNotFoundError, KeyError) as exc:
        log.die(f"找不到目标 {name}：{exc}")


class Context:
    def __init__(self, target, workdir=None, dry_run=False):
        self.t = load_target(target) if isinstance(target, str) else target
        self.dry_run = dry_run

        src = os.environ.get("REFRACT_DONORS", self.t.get("source_root", "donors"))
        self.source_root = src if os.path.isabs(src) else os.path.join(REPO, src)
        self.source_root = os.path.normpath(self.source_root)   # 缺失时由 init 阶段补齐

        self.derived_root = os.path.join(REPO, self.t.get("derived_root", DERIVED_DIR))

        default_work = self.t.get("workdir") or os.path.join(
            "build", f"{self.t['name']}-{time.strftime('%Y%m%d-%H%M%S')}")
        self.work = workdir or os.path.join(REPO, default_work)
        self.work = os.path.realpath(self.work)  # mount 输出使用真实路径
        os.makedirs(self.work, exist_ok=True)
        self._ssh = None   # 由 core.ramdisk 建立会话后注入
        self._source_mounts = {}
        self._owned_source_mounts = {}  # 本次挂载点 → 源 DMG，复用的挂载不登记
        # 安装与启动组件并行构建时两个线程共用源镜像：挂载加锁，并行期间不卸载
        self._mount_lock = threading.RLock()
        self.hold_source_mounts = 0
        self._input_hashes = {}
        self._device_system_verified = False
        self.patch_reports = {}
        self.installation = None
        # donor 快照目录（<这一代>/donors/<ECID>，见 target.generation_dir）。设置后所有 device_s1 来源从快照读取，
        # 不再依赖设备上的原 SystemA；覆盖 s1 之后必须使用快照。
        self.donor_dir = None
        # 系统绑定（refract.py --system）：{'id': '15-1', 'version': '15', 'system': 4, 'data': 5, 'names': {...}}
        self.slot = None
        # 实验性：安装时不重建 Data 卷（--keep-data）。
        self.keep_data = False
        # 端到端装完、启动前设置的开机方式（--llb）：'dfu' 默认进 DFU / 'restore' 正常开机 / None 不改。
        self.llb_mode = None
        self._derived_ready = False

    def hook(self, name, *args):
        """调用目标的钩子（清单 hooks 指向的模块里的同名函数）；没有就返回 None。"""
        module = self.t.get("hooks")
        fn = getattr(importlib.import_module(module), name, None) if module else None
        return fn(self, *args) if fn else None

    @property
    def native(self):
        """原机系统的 IPSW/rootfs 来源名（source_profiles 的键）。"""
        return self.t["native"]["profile"]

    # ---- 路径解析 ----
    def src(self, rel):
        """本地 donor 目录下的绝对路径。"""
        p = os.path.join(self.source_root, rel)
        return p

    def req(self, rel):
        """同 src，但不存在直接报错（必需文件）。"""
        p = self.src(rel)
        if not os.path.exists(p):
            log.die(f"缺少必需文件: {p}")
        return p

    def tool(self, key):
        rel = self.t["tools"].get(key)
        if rel is None:
            log.die(f"目标清单未声明工具: {key}")
        candidates = rel if isinstance(rel, (list, tuple)) else [rel]
        problems = []
        for candidate in candidates:
            path = os.path.join(REPO, candidate)
            issue = tool_issue(path)
            if issue is None:
                return path
            problems.append(f"{candidate}: {issue}")
        log.die(f"工具 {key} 不可用：\n" + "\n".join(problems) +
                "\n请运行 tools/bootstrap.sh 或用 Python 3.10+ 执行 tools/setup.py --host-only")

    def local(self, rel):
        """仓库内源码或工具路径。"""
        path = os.path.join(REPO, rel)
        if not os.path.exists(path):
            log.die(f"缺少本地文件: {path}")
        return path

    def ensure_derived(self):
        """缺少从 IPSW 生成的输入时，现场生成。"""
        if self._derived_ready:
            return
        builder = importlib.import_module(self.t.get("input_builder", "tools.extract_ipsw"))
        if not self.t.get("ipsw_inputs") and all(
                os.path.exists(os.path.join(self.derived_root, rel)) for rel in builder.OUTPUTS):
            return
        log.log("从 IPSW 生成构建输入…")
        if hasattr(builder, "generate_for"):
            builder.generate_for(self)          # 输入来自 n56/n66/j96 之外的 IPSW 时由目标自己取
            self._derived_ready = True
            return
        builder.generate(self.ipsw_input(self.native), self.ipsw_input("n66"),
                         self.ipsw_input("j96"), out=Path(self.derived_root))
        self._derived_ready = True

    def derived(self, key):
        rel = self.t["derived"].get(key)
        if rel is None:
            log.die(f"目标清单未声明派生输入: {key}")
        path = os.path.normpath(os.path.join(self.derived_root, rel))
        if key in ("ibss_src", "ibec_dec"):
            if not os.path.exists(path):
                self._decrypt_iboot()
            return path
        self.ensure_derived()
        return path

    def _decrypt_iboot(self):
        sys.path.insert(0, os.path.join(REPO, "tools"))
        try:
            import extract_ipsw
        finally:
            sys.path.pop(0)
        log.log("解密 iBSS/iBEC：设备需处于 DFU…")
        paths = [os.path.normpath(os.path.join(self.derived_root, self.t["derived"][k])) for k in ("ibss_src", "ibec_dec")]
        extract_ipsw.decrypt_iboot(self.ipsw_input(self.native), self.tool("gaster"), self.tool("iBoot64Patcher"),
                                   self.t["device"]["model"], *paths)

    def donor(self, key):
        if key in self.t.get("derived", {}):
            return self.derived(key)
        rel = self.t["donors"].get(key)
        if rel is None:
            log.die(f"目标清单未声明 donor: {key}")
        return self.req(rel)

    def im4m(self):
        """这一代设备的 IM4M（<这一代>/IM4M.bin，见 target.generation_dir）。

        ⚠ 刷机后 onboard APTicket 变化，所有启动组件用 -M 签名；务必先 extract-im4m。
        """
        local = os.path.join(target.generation_dir(), "IM4M.bin")
        if not os.path.exists(local):
            log.die(f"缺少 {local}：请先运行 extract-im4m")
        return local

    def im4m_is_fresh(self):
        return os.path.exists(os.path.join(target.generation_dir(), "IM4M.bin"))

    def wk(self, name):
        """工作目录下的路径（产物）。"""
        return os.path.join(self.work, name)

    def set_ipsw_input(self, kind, path):
        self.t.setdefault("ipsw_inputs", {})[kind] = os.path.abspath(path)

    def ipsw_input(self, kind):
        path = self.t.get("ipsw_inputs", {}).get(kind)
        source = None
        if not path:
            name = self.t.get("source_profiles", {}).get(kind, {}).get("ipsw")
            if not name:
                log.die(f"{kind} profile 未声明 ipsw 文件名")
            path = os.path.join(IPSW_DIR, name)
            source = SOURCES.get(name)
            if source and not os.path.exists(path) and not self.dry_run:
                from . import ipsw_download      # 用到 fcntl，只看补丁清单的宿主不需要
                if ipsw_download.confirmed(name, source["size"]):
                    ipsw_download.fetch(path, **source)
        if not os.path.isfile(path):
            hint = "（自己放进去，或设 REFRACT_DOWNLOAD_IPSW=1 让它下载）" if source else ""
            log.die(f"找不到 {kind} IPSW: {path}{hint}")
        expected = self.t.get("source_profiles", {}).get(kind, {})
        with zipfile.ZipFile(path) as archive:
            try:
                restore = plistlib.loads(archive.read("Restore.plist"))
            except KeyError:
                log.die(f"{kind} 输入不是有效 IPSW: {path}")
        build = restore.get("ProductBuildVersion")
        if build is None:
            build = restore.get("BuildIdentities", [{}])[0].get("Info", {}).get("BuildNumber")
        if expected.get("build") and build != expected["build"]:
            log.die(f"{kind} IPSW build 为 {build}，当前 profile 需要 {expected['build']}")
        digest = self._record_input_hash(kind + "_ipsw", path)
        if source and digest != source["sha256"]:
            log.warn(f"{path} 的 sha256 与官方文件不一致，可能没下完整：删掉它再运行会自动重新下载")
        return path

    def _record_input_hash(self, name, path):
        if name in self._input_hashes:
            return self._input_hashes[name]
        digest = hashlib.sha256()
        with open(path, "rb") as stream:
            for chunk in iter(lambda: stream.read(8 * 1024 * 1024), b""):
                digest.update(chunk)
        value = digest.hexdigest()
        self._input_hashes[name] = value
        with open(self.wk("input-manifest.json"), "w") as out:
            json.dump(self._input_hashes, out, indent=2, sort_keys=True)
            out.write("\n")
        return value

    def rootfs_dmg(self, kind):
        """rootfs DMG：优先用 ipsw/cache/，否则从 IPSW 提取到该目录。"""
        profile = self.t.get("source_profiles", {}).get(kind, {})
        entry = profile.get("rootfs_entry")
        if not entry and profile.get("device_class"):
            # 没写死 DMG 文件名时按 BuildManifest 里该机型的 OS 项取
            with zipfile.ZipFile(self.ipsw_input(kind)) as archive:
                manifest = plistlib.loads(archive.read("BuildManifest.plist"))
            if manifest["ProductBuildVersion"] != profile["build"]:
                log.die(f"{kind} 需要 build {profile['build']}，IPSW 是 {manifest['ProductBuildVersion']}")
            entry = next(item["Manifest"]["OS"]["Info"]["Path"]
                         for item in manifest["BuildIdentities"]
                         if item["Info"]["DeviceClass"].lower() == profile["device_class"])
        if not entry:
            log.die(f"{kind} profile 未声明 rootfs_entry")
        donor_key = kind + "_rootfs_dmg"
        directory = os.path.join(IPSW_DIR, "cache")
        path = os.path.join(directory, os.path.basename(entry))
        if os.path.exists(path):
            self._record_input_hash(donor_key, path)
            return path
        os.makedirs(directory, exist_ok=True)
        ipsw = self.ipsw_input(kind)
        with zipfile.ZipFile(ipsw) as archive:
            try:
                info = archive.getinfo(entry)
            except KeyError:
                log.die(f"{kind} IPSW 中没有 {entry}")
            log.log(f"从 {kind} IPSW 提取 rootfs DMG…")
            partial = path + ".part"
            with archive.open(info) as source, open(partial, "wb") as dest:
                shutil.copyfileobj(source, dest, 8 * 1024 * 1024)
            os.replace(partial, path)
        self._record_input_hash(donor_key, path)
        return path

    def verify_device_system(self, ssh):
        if self._device_system_verified:
            return
        if self.donor_dir:
            # 快照模式：版本信息来自快照，不读取设备上的 SystemA。
            path = os.path.join(self.donor_dir, "System/Library/CoreServices/SystemVersion.plist")
            try:
                with open(path, "rb") as stream:
                    version = plistlib.load(stream)
            except Exception as exc:
                log.die(f"无法读取 donor 快照中的版本文件: {exc}")
        else:
            ssh.mount(self.t["mounts"]["native"], "/mnt1", ro=True)
            path = "/mnt1/System/Library/CoreServices/SystemVersion.plist"
            try:
                version = plistlib.loads(ssh.sh(f'cat "{path}"'))
            except Exception as exc:
                log.die(f"无法读取 SystemA 版本: {exc}")
        actual = version.get("ProductBuildVersion")
        expected = self.t["native"]["build"]
        if actual != expected:
            log.die(f"SystemA build 为 {actual}，原机系统应为 {expected}")
        self._device_system_verified = True

    def mount_userland(self):
        """目标用户态底包（ports 的 userland 指向的 source profile）的只读 rootfs。"""
        return self.mount_rootfs(self.t["userland"])

    def mount_rootfs(self, kind):
        # rootfs_alias：补丁里按角色名（如 n66）取 rootfs，实际换成同角色的别台机型（如 N61 取 4.7" 的 n71）
        kind = self.t.get("rootfs_alias", {}).get(kind, kind)
        with self._mount_lock:
            return self._mount_rootfs(kind)

    def _mount_rootfs(self, kind):
        if kind in self._source_mounts:
            return self._source_mounts[kind][1]
        dmg = self.rootfs_dmg(kind)
        from . import dmg as dmgs
        mountpoint = dmgs.reusable(dmg)
        owned = mountpoint is None
        if owned:
            mountpoint = self.wk(os.path.join("mounts", kind))
            source = dmgs.attach(dmg, mountpoint, verify=True)
        else:
            source = mountpoint
            log.log(f"复用 {kind} 只读 rootfs：{mountpoint}")

        def fail(message):
            if owned:
                try:
                    dmgs.detach(mountpoint, source=dmg, retry_busy=True)
                except (OSError, RuntimeError, subprocess.SubprocessError, plistlib.InvalidFileException) as exc:
                    message += f"；无法确认源镜像已卸载：{mountpoint}（{exc}）"
            log.die(message)

        version_path = os.path.join(source, "System/Library/CoreServices/SystemVersion.plist")
        try:
            with open(version_path, "rb") as stream:
                version = plistlib.load(stream)
        except Exception as exc:
            fail(f"无法读取 {kind} rootfs 版本文件: {exc}")
        # rootfs 流写要原样带上 APFS 属主和透明解压后的内容：hdiutil 要 -owners on，
        # apfs-fuse 不能传 uid=/gid=，也不能用 7z 代替。
        st = os.stat(version_path)
        if st.st_uid != 0 or st.st_gid != 0:
            fail(f"{kind} rootfs 未保留 APFS 属主（{st.st_uid}:{st.st_gid}）")
        launchd = os.path.join(source, "sbin/launchd")
        if os.path.exists(launchd) and os.path.getsize(launchd) == 0:
            fail(f"{kind} rootfs 的 Apple 压缩文件未解压（{launchd} 为空）")
        actual = version.get("ProductBuildVersion")
        expected = self.t.get("source_profiles", {}).get(kind, {}).get("build")
        if expected and actual != expected:
            fail(f"{kind} rootfs build 为 {actual}，当前 profile 需要 {expected}")
        self._source_mounts[kind] = (mountpoint, source)
        if owned:
            self._owned_source_mounts[mountpoint] = dmg
        return source

    def close_source_mounts(self):
        from . import dmg as dmgs
        with self._mount_lock:
            if self.hold_source_mounts:
                return
            errors = []
            for key, (point, _) in reversed(list(self._source_mounts.items())):
                del self._source_mounts[key]
                source = self._owned_source_mounts.pop(point, None)
                if source is None:
                    continue
                try:
                    # 能走到这里的都是本次挂载的只读源镜像；忙碌时重试，强制卸载前另有只读/空闲检查。
                    dmgs.detach(point, source=source, retry_busy=True)
                    log.log(f"已确认源镜像卸载：{key}")
                except (OSError, RuntimeError, subprocess.SubprocessError, plistlib.InvalidFileException) as exc:
                    detail = b" ".join(filter(None, (getattr(exc, "stdout", None), getattr(exc, "stderr", None))))
                    errors.append(f"{point}（{detail.decode(errors='replace').strip() or exc}）")
            if errors:
                message = "无法确认以下宿主源镜像已卸载：" + "、".join(errors)
                if sys.exc_info()[0] is not None:
                    log.warn(message)  # 不覆盖原阶段失败的原因
                else:
                    log.die(message)

    # ---- SSH（ramdisk 会话注入后可用）----
    @property
    def ssh(self):
        if self._ssh is None:
            log.die("ramdisk SSH 会话未建立；先执行 ramdisk 阶段")
        return self._ssh
