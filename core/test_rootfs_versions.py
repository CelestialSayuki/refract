"""rootfs 补丁的断点版本：checkpoint_key(ctx) 钩子、TrustCache 指纹带上断点版本、build/boot 前比对断点的警告；
设备层自编程序（homed、winbuttons、autobrightness、oscar、thermal）的断点跟着源码摘要，层只写不经 firmlink 的路径，
rootfs.ipados 故意不声明断点版本。不需要设备。core.flow 在 Windows 上导入不了（fcntl），相关用例跳过。"""
import hashlib
import importlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("REFRACT_DEVICE", "j81")

from core import log
from core import patch as patchmod
from patches.system.macos12.impl.rootfs import build_inputs, data_volume

try:
    from core import flow
    FLOW_ERROR = None
except (ImportError, OSError, TypeError) as exc:      # Windows：没有 fcntl、ctypes 找不到 libc
    flow, FLOW_ERROR = None, exc

# 21G115 系统卷 usr/share/firmlinks（与 build 日志里 rootfs.macos_data 设的 17 条 + /AppleInternal 一致）
FIRMLINKS_21G115 = "".join(f"/{p}\t{p}\n" for p in (
    "AppleInternal", "Applications", "Library", "System/Library/Caches", "System/Library/Assets",
    "System/Library/PreinstalledAssets", "System/Library/AssetsV2", "System/Library/PreinstalledAssetsV2",
    "System/Library/CoreServices/CoreTypes.bundle/Contents/Library", "System/Library/Speech", "Users", "Volumes",
    "cores", "opt", "private", "usr/libexec/cups", "usr/local", "usr/share/snmp"))

DEVICE = "patches.device.t7001.macos12"
# 断点随源码走、会在装好的系统上自动重跑的设备层：(叶子模块, impl 模块, 层里会写的路径常量)
REDEPLOYED = {
    "homed": ("homed", ("DAEMON", "PLIST")),
    "winbuttons": ("winbuttons", ("AGENT_BINARY", "PLIST")),
    "autobrightness": ("autobrightness", ("DAEMON", "PLIST")),
    "oscar": ("oscar", ("DAEMON", "PLIST", "FIRMWARE", "ROTATE", "ROTATE_PLIST")),
    "thermal": ("thermal", ("DAEMON", "PLIST", "CONFIG_DIR")),
}


def _patch_class(module):
    return next(v for v in vars(module).values()
                if isinstance(v, type) and issubclass(v, patchmod.Patch) and v is not patchmod.Patch)


class Keyed(patchmod.Patch):
    """不注册（没有 id）：按 ctx 算断点的补丁。"""
    role = "overlay"
    settings = {"flag": False}

    def checkpoint_key(self, ctx):
        return "K" + str(ctx.t.get("input", ""))


class Versioned(patchmod.Patch):
    role = "overlay"
    checkpoint_version = "v1"


class Plain(patchmod.Patch):
    role = "overlay"


class Declared(unittest.TestCase):
    def test_checkpoint_declared(self):
        self.assertTrue(patchmod.checkpoint_declared(Keyed()))
        self.assertTrue(patchmod.checkpoint_declared(Versioned()))
        self.assertFalse(patchmod.checkpoint_declared(Plain()))
        self.assertTrue(patchmod.checkpoint_declared(SimpleNamespace(checkpoint_version=2)))

    def test_broken_property_is_still_declared(self):
        class Broken(patchmod.Patch):
            @property
            def checkpoint_version(self):
                raise AttributeError("算不出来")
        self.assertTrue(patchmod.checkpoint_declared(Broken()))


@unittest.skipIf(FLOW_ERROR is not None, f"本机无法导入 core.flow：{FLOW_ERROR}")
class FlowCheckpoints(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def make(self, patches, **t):
        f = flow.Flow.__new__(flow.Flow)
        t = dict(name="j81-macos12", mounts={"system_b": 1, "data_b": 2}, bootargs="x", version="macos12", **t)
        f.ctx = SimpleNamespace(t=t, dry_run=False, wk=lambda name: os.path.join(self.tmp.name, name))
        f.sel = {"rootfs": patches}
        f.allow_manual = False
        return f

    def test_marker_prefers_checkpoint_key(self):
        f = self.make([], input="1")
        stub = SimpleNamespace(checkpoint_key=lambda ctx: "key-" + ctx.t["input"], checkpoint_version="ignored",
                               settings={})
        self.assertEqual(f._marker_version(stub), "key-1")
        self.assertEqual(f._marker_version(Keyed()), "K1|settings=" + json.dumps({"flag": False}))  # 格式不变
        self.assertEqual(f._marker_version(Versioned()), "v1")
        self.assertEqual(f._marker_version(Plain()), "")

    def test_tc_inputs_follow_rootfs_versions(self):
        keyed = Keyed()
        keyed.id = "rootfs.keyed"
        plain = Plain()
        plain.id = "rootfs.plain"
        f = self.make([keyed, plain], input="1")
        with mock.patch.object(flow.Flow, "_im4m_digest", return_value=None):
            self.assertEqual(f._rootfs_versions(), {"rootfs.keyed": f._marker_version(keyed)})
            before = f._component_inputs()
            f.ctx.t["input"] = "2"                                    # 补丁的输入变了
            after = f._component_inputs()
            self.assertNotEqual(before["TC"], after["TC"])
            self.assertEqual({k: v for k, v in before.items() if k != "TC"},
                             {k: v for k, v in after.items() if k != "TC"})   # 只有 TC 跟着变

    def test_boot_layers_follow_declared_versions(self):
        """内核、设备树补丁的代码变了，boot 只重建对应组件；没声明版本的不影响指纹。"""
        for layer, name in (("kc", "KC"), ("dt", "DT")):
            f = self.make([])
            p = SimpleNamespace(id=layer + ".x", checkpoint_version="1", settings={})
            f.sel[layer] = [p]
            with mock.patch.object(flow.Flow, "_im4m_digest", return_value=None):
                before = f._component_inputs()
                p.checkpoint_version = "2"
                after = f._component_inputs()
            self.assertEqual([k for k in before if before[k] != after[k]], [name])

    def test_tc_fingerprint_unchanged_without_versions(self):
        """没有声明断点版本、也没有开关的目标：TC 指纹与加这个功能之前逐字节相同（不加 rootfs_versions / settings 键），
        旧启动包不会被判成过期。期望值按原来的公式在这里单独算一遍。"""
        plain = Plain()
        plain.id = "rootfs.plain"
        f = self.make([plain])
        with mock.patch.object(flow.Flow, "_im4m_digest", return_value="t"):
            actual = f._component_inputs()["TC"]
        old = dict(target="j81-macos12", mounts={"system_b": 1, "data_b": 2}, data_protection="encrypted",
                   mode=flow.selected_mode(f.ctx.t) if flow.ios_major(f.ctx.t) >= 15 else None,
                   rootfs=["rootfs.plain"], im4m="t")
        self.assertEqual(actual, hashlib.sha256(json.dumps(old, sort_keys=True).encode()).hexdigest()[:16])

    def run_overlay(self, p, value, fail=False):
        """跑一次 patch-rootfs 的 overlay；返回 apply 看到的旧断点，跳过时返回 "skipped"。"""
        f = self.make([p], input=value)
        seen = ["skipped"]

        def apply(ctx, art=None):
            seen[:] = [ctx.previous_checkpoint]
            if fail:
                raise RuntimeError("写到一半断了")
        with mock.patch.object(p, "apply", apply, create=True), mock.patch.object(flow.log, "log"):
            if fail:
                self.assertRaises(RuntimeError, f._run_patches, ["overlay"])
            else:
                f._run_patches(["overlay"])
        return seen[0]

    def test_failed_rerun_voids_old_checkpoint(self):
        """A 装好 → 换成 B 写到一半断 → 换回 A：设备上是半份 B，不能因为 A 的旧断点还在就跳过。"""
        p = Keyed()
        p.id = "rootfs.keyed"
        done = 'KA|settings={"flag": false}'
        self.assertIsNone(self.run_overlay(p, "A"))
        self.assertEqual(self.run_overlay(p, "A"), "skipped")
        self.assertEqual(self.run_overlay(p, "B", fail=True), done)      # 旧断点删之前读给补丁
        self.assertIsNone(self.run_overlay(p, "A"))                      # 重写
        self.assertEqual(self.run_overlay(p, "A"), "skipped")

    def test_patches_that_cannot_rerun_keep_their_checkpoint(self):
        """装好的系统上重跑必然失败的（rootfs.ipados）：改开关失败后改回去，照旧跳过，不新增重跑。
        没声明断点版本和开关的（macos_userland、finish…）断点内容固定，永远走不到作废那一步。"""
        p = Keyed()
        p.id, p.keep_stale_checkpoint = "rootfs.keyed", True
        self.run_overlay(p, "A")
        self.run_overlay(p, "B", fail=True)
        self.assertEqual(self.run_overlay(p, "A"), "skipped")
        plain = Plain()
        plain.id = "rootfs.plain"
        self.run_overlay(plain, "A")
        self.assertEqual(self.run_overlay(plain, "B"), "skipped")

    def test_new_data_volume_is_recorded(self):
        """Data 卷新建过才写 DATA_CREATED；--keep-data 沿用旧卷时不写。"""
        for created in ((2, "uuid"), None):
            with self.subTest(created=created):
                f = self.make([], volumes={})
                f.rd = None
                f.ctx.slot = {"id": "x", "data": 2, "system": 6}
                f.ctx.keep_data = created is None
                f.ctx.hook = lambda *a: None
                path = Path(f.ctx.wk(patchmod.DATA_CREATED))
                path.unlink(missing_ok=True)
                with mock.patch.object(flow, "Apfs") as apfs, mock.patch.object(flow.log, "warn"), \
                        mock.patch("core.slots_device.validate_slot_volume_names"), \
                        mock.patch("core.slots_device.ensure_slot_volumes", return_value=created), \
                        mock.patch("core.slots.mutate"), mock.patch("core.slots_cli.state_path"):
                    apfs.return_value.volumes.return_value = []
                    f._slot_prepare_volumes()
                self.assertEqual(path.exists(), created is not None)

    def test_warns_when_device_is_behind(self):
        patches = []
        for pid, cls, role, manual in (("rootfs.same", Versioned, "overlay", False),
                                       ("rootfs.changed", Keyed, "overlay", False),
                                       ("rootfs.missing", Plain, "finalize", False),
                                       ("rootfs.manual", Plain, "overlay", True),
                                       ("rootfs.stream", Plain, "stream", False)):
            p = cls()
            p.id, p.role, p.manual = pid, role, manual
            patches.append(p)
        f = self.make(patches, input="new")
        ckpt = f.ctx.wk(".checkpoints")
        os.makedirs(ckpt)
        with mock.patch.object(log, "warn") as warn, mock.patch.object(log, "log"):
            f._warn_rootfs_behind()
            warn.assert_not_called()                                  # 还没装（没有完成标记）：不查
            open(os.path.join(ckpt, flow.ROOTFS_DONE), "w").close()
            with open(os.path.join(ckpt, "rootfs.same"), "w") as fp:
                fp.write("v1")
            with open(os.path.join(ckpt, "rootfs.changed"), "w") as fp:
                fp.write("Kold|settings=" + json.dumps({"flag": False}))
            f._warn_rootfs_behind()
            text = "\n".join(str(c.args[0]) for c in warn.call_args_list)
        self.assertIn("请先 patch-rootfs", text)
        self.assertIn("rootfs.changed", text)
        self.assertIn("rootfs.missing（没跑过或没跑完）", text)
        for quiet in ("rootfs.same", "rootfs.manual", "rootfs.stream"):
            self.assertNotIn(quiet, text)
        with mock.patch.object(log, "warn") as warn, mock.patch.object(log, "log") as info:
            with open(os.path.join(ckpt, "rootfs.changed"), "w") as fp:
                fp.write(f._marker_version(patches[1]))
            open(os.path.join(ckpt, "rootfs.missing"), "w").close()
            f._warn_rootfs_behind()
            f._warn_rootfs_behind()
            warn.assert_not_called()                                  # 都对上了
            info.assert_called_once()                                 # 没声明断点的如实说明，一次运行只说一行
            self.assertIn("rootfs.missing", info.call_args.args[0])
            for known in ("rootfs.same", "rootfs.changed", "rootfs.manual"):
                self.assertNotIn(known, info.call_args.args[0])

    def installed(self, *patches, **t):
        f = self.make(list(patches), **t)
        ckpt = f.ctx.wk(".checkpoints")
        os.makedirs(ckpt, exist_ok=True)
        for name in (flow.ROOTFS_DONE, *(p.id for p in patches)):
            open(os.path.join(ckpt, name), "w").close()
        return f

    def failing(self, exc, pid="rootfs.failing"):
        p = Keyed()
        p.id, p.checkpoint_key = pid, mock.Mock(side_effect=exc)
        return p

    def test_warning_never_stops_the_build(self):
        """比对时出什么错（缺输入、log.die、断点读不了）都只提示，不影响其他补丁的比对。"""
        for exc in (patchmod.InputMissing("没有安装包"), log.Die(1), OSError("x"), ValueError("x")):
            old = Versioned()
            old.id = "rootfs.old"
            f = self.installed(self.failing(exc), old)
            with self.subTest(exc=type(exc).__name__), mock.patch.object(log, "warn") as warn, \
                    mock.patch.object(log, "log") as info:
                f._warn_rootfs_behind()
                self.assertIn("rootfs.old", "\n".join(str(c.args[0]) for c in warn.call_args_list))
                self.assertIn("rootfs.failing", info.call_args.args[0])
        with mock.patch.object(flow, "rootfs_complete", side_effect=PermissionError("x")), \
                mock.patch.object(log, "warn") as warn:
            f._warn_rootfs_behind()
            warn.assert_called_once()

    def test_missing_input_stops_real_runs_only(self):
        p = self.failing(patchmod.InputMissing("没有安装包"))
        f = self.make([p])
        with mock.patch("sys.stderr"), self.assertRaises(log.Die) as caught:
            f._marker_version(p)
        self.assertIn("没有安装包", caught.exception.message)
        f.ctx.dry_run = True
        with mock.patch.object(log, "warn") as warn, mock.patch.object(flow.Flow, "_im4m_digest", return_value=None):
            self.assertEqual(set(f._component_inputs()), set(flow.Flow.COMPONENTS))     # boot --dry-run 走这里
            warn.assert_called_once()
            p.checkpoint_key.side_effect = OSError("x")
            f._component_inputs()

    def test_dry_run_computes_nothing(self):
        p = self.failing(patchmod.InputMissing("没有安装包"))
        p.replaces = mock.Mock(side_effect=AssertionError("dry-run 不该构建"))
        p.apply = mock.Mock()
        f = self.make([p])
        f.ctx.dry_run = True
        with mock.patch.object(log, "log"):
            f._run_patches(["stream"])
            f._run_patches(["overlay", "finalize"])
        p.checkpoint_key.assert_not_called()
        p.apply.assert_not_called()
        self.assertFalse(os.path.exists(f.ctx.wk(".checkpoints")))


class Firmlinks(unittest.TestCase):
    def test_sources(self):
        sources = data_volume.firmlink_sources(FIRMLINKS_21G115 + "# 注释\n\n")
        self.assertEqual(len(sources), 18)
        self.assertIn("usr/libexec/cups", sources)

    def layer(self, *rels):
        root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, root)
        for rel in rels:
            path = os.path.join(root, *rel.split("/"))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            open(path, "w").close()
        return root

    def test_firmlinked(self):
        sources = data_volume.firmlink_sources(FIRMLINKS_21G115)
        ok = self.layer("usr/libexec/refract-homed", "System/Library/LaunchAgents/com.refract.homed.plist",
                        "usr/standalone/firmware/oscar/x.bin")
        self.assertEqual(data_volume.firmlinked(ok, sources), [])
        bad = self.layer("usr/libexec/cups/x", "Library/LaunchAgents/a.plist", "usr/libexec/refract-homed")
        self.assertEqual(data_volume.firmlinked(bad, sources),
                         ["Library", "Library/LaunchAgents", "Library/LaunchAgents/a.plist",
                          "usr/libexec/cups", "usr/libexec/cups/x"])

    def test_empty_list_is_an_error(self):
        for text in ("", "\n", "# 注释\n", "Library\tLibrary\n", "/\t\n"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                data_volume.firmlink_sources(text)
        with self.assertRaises(ValueError):
            data_volume.firmlinked(self.layer("usr/libexec/x"), [])

    def test_other_spellings_of_a_landing(self):
        """根下的 etc/var/tmp 链接、大小写、System/Volumes/Data 前缀都算落在 firmlink 上。"""
        sources = data_volume.firmlink_sources(FIRMLINKS_21G115)
        for rel in ("etc/hosts", "var/db/x", "tmp/x", "ETC/hosts", "library/x", "LIBRARY/x", "usr/Local/bin/x",
                    "USR/LIBEXEC/CUPS/x", "System/Volumes/Data/Library/x", "system/volumes/data/private/x",
                    "System/Volumes/Data/usr/libexec/x", "home/x", "system/library/coreservices/coretypes.bundle/"
                    "contents/library/x"):
            with self.subTest(rel=rel):
                self.assertIn(rel, data_volume.firmlinked(self.layer(rel), sources))
        for rel in ("usr/libexec/cupsd", "usr/lib/x", "Library2/x", "System/Library/etc/x", "usr/share/snmp2",
                    "System/Library/CoreServices/x"):
            with self.subTest(rel=rel):
                self.assertEqual(data_volume.firmlinked(self.layer(rel), sources), [])

    def device(self, text, state=b"set\n"):
        """text 为 None：清单读不到（ssh.sh 在 check=True 时直接退出）。"""
        def sh(cmd, check=True):
            if cmd.startswith("cat "):
                if text is None:
                    if check:
                        log.die("远端命令失败(1)")
                    return b""
                return text.encode()
            calls.append(cmd)
            return state
        calls = []
        return SimpleNamespace(ssh=SimpleNamespace(sh=sh)), calls

    def test_check_layer(self):
        good, bad = self.layer("usr/libexec/x"), self.layer("Library/Preferences/x.plist")
        ctx, calls = self.device(FIRMLINKS_21G115)
        data_volume.check_layer(ctx, good, "rootfs.t")
        self.assertEqual(calls, [])                                   # 没碰落点：不用去试 firmlink 设了没有
        with mock.patch("sys.stderr"), self.assertRaises(log.Die):
            data_volume.check_layer(ctx, bad, "rootfs.t")             # 已设置：停
        fresh, _ = self.device(FIRMLINKS_21G115, b"unset\n")
        with mock.patch.object(log, "log"):
            data_volume.check_layer(fresh, bad, "rootfs.t")           # 读到了、还没设（全新安装）：放行
        odd, _ = self.device(FIRMLINKS_21G115, b"")
        with mock.patch("sys.stderr"), self.assertRaises(log.Die):
            data_volume.check_layer(odd, bad, "rootfs.t")             # 判断不了：按已设置处理
        for text in (None, "", "乱码\n"):                              # 读取失败、空的：层没问题也停
            with self.subTest(text=text), mock.patch("sys.stderr"), self.assertRaises(log.Die):
                data_volume.check_layer(self.device(text)[0], good, "rootfs.t")

    @unittest.skipUnless(os.name == "posix", "要 POSIX sh")
    def test_probe_script(self):
        """firmlinks_set 发到设备上的那段脚本：在假的 /mnt6 上真跑。"""
        root = Path(self.layer("Library/x", "usr/local/x", "System/Library/x"))
        sources = ["AppleInternal", "Library", "usr/local"]

        def sh(cmd, check=True):
            return subprocess.run(["/bin/sh", "-c", cmd.replace("/mnt6", str(root))], capture_output=True).stdout
        ctx = SimpleNamespace(ssh=SimpleNamespace(sh=sh))
        self.assertFalse(data_volume.firmlinks_set(ctx, sources))
        self.assertEqual(list(root.rglob(".refract-probe")), [])
        if os.geteuid() != 0:
            os.chmod(root / "usr/local", 0o555)                       # 设了 firmlink 的目录 mkdir 报 EPERM
            self.addCleanup(os.chmod, root / "usr/local", 0o755)
            self.assertTrue(data_volume.firmlinks_set(ctx, sources))
            os.chmod(root / "usr/local", 0o755)
        marker = root / data_volume.BOOT_UTIL_ORIG
        marker.parent.mkdir(parents=True)
        marker.touch()
        self.assertTrue(data_volume.firmlinks_set(ctx, sources))


class DeviceLayers(unittest.TestCase):
    def test_paths_not_under_firmlinks(self):
        sources = data_volume.firmlink_sources(FIRMLINKS_21G115)
        for impl, names in REDEPLOYED.values():
            module = importlib.import_module(f"{DEVICE}.impl.rootfs.{impl}")
            for name in names:
                path = getattr(module, name).strip("/")
                with self.subTest(module=impl, path=path):
                    self.assertFalse(any(path == s or path.startswith(s + "/") for s in sources))

    def ctx(self, ipad="19H380", mac="21G115"):
        return SimpleNamespace(t={"gpu_source": "j81", "userland": "mac",
                                  "source_profiles": {"j81": {"build": ipad}, "mac": {"build": mac}}})

    def version(self, leaf, ctx=None):
        patch = _patch_class(importlib.import_module(f"{DEVICE}.rootfs.{leaf}"))()
        self.assertTrue(patchmod.checkpoint_declared(patch))
        key = patch.checkpoint_key
        return key(ctx or self.ctx()) if callable(key) else patch.checkpoint_version

    def test_checkpoint_follows_source_digest(self):
        for leaf, (impl, _) in REDEPLOYED.items():
            module = importlib.import_module(f"{DEVICE}.impl.rootfs.{impl}")
            with self.subTest(leaf=leaf), mock.patch.object(module, "source_digest", return_value="f" * 64):
                self.assertEqual(self.version(leaf), "f" * 16)

    def test_checkpoint_follows_shared_inputs(self):
        """共用的签名代码、工具链版本变了，自编程序的各层都要重装；取不到工具链版本时是固定值。"""
        from patches.system.macos12.rootfs import macos_tools
        versions = lambda: {**{leaf: self.version(leaf) for leaf in REDEPLOYED},
                            **{m.__name__: m.source_digest() for m in macos_tools._modules()}}
        with mock.patch.object(build_inputs, "toolchain", return_value=""):
            before = versions()
            self.assertEqual(versions(), before)
            with tempfile.TemporaryDirectory() as tmp:
                changed = Path(tmp) / "ios_binary.py"
                changed.write_bytes(Path(build_inputs.ios_binary.__file__).read_bytes() + b"\n# x\n")
                with mock.patch.object(build_inputs.ios_binary, "__file__", str(changed)):
                    signing = versions()
        with mock.patch.object(build_inputs, "toolchain", return_value="xcode-1"):
            newer = versions()
        for name, value in before.items():
            with self.subTest(name=name):
                self.assertNotEqual(signing[name], value)
                self.assertNotEqual(newer[name], value)

    def test_checkpoint_follows_system_images(self):
        for leaf, images in (("oscar", ("ipad",)), ("thermal", ("ipad", "mac"))):
            for image in images:
                with self.subTest(leaf=leaf, image=image):
                    self.assertNotEqual(self.version(leaf), self.version(leaf, self.ctx(**{image: "另一个版本"})))

    def test_toolchain_fallback_is_stable(self):
        fresh = build_inputs.toolchain.__wrapped__
        with mock.patch.object(build_inputs.sys, "platform", "win32"):
            self.assertEqual(fresh(), "")
        with mock.patch.object(build_inputs.sys, "platform", "darwin"):
            for failure in (OSError("x"), subprocess.TimeoutExpired("x", 1)):
                with mock.patch.object(build_inputs.subprocess, "run", side_effect=failure):
                    self.assertEqual(fresh(), "")
            with mock.patch.object(build_inputs.subprocess, "run", return_value=SimpleNamespace(stdout="/没有\n")):
                self.assertEqual(fresh(), "")

    def test_signing_leftovers_are_not_deployed(self):
        with tempfile.TemporaryDirectory() as tmp:
            for rel in ("usr/libexec/a", "usr/libexec/a.entitlements", "usr/share/own.entitlements"):
                path = Path(tmp) / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
            self.assertEqual(build_inputs.sidecars(tmp), ["usr/libexec/a.entitlements"])     # 镜像自带的不动
            impl = SimpleNamespace(OBSOLETE=("old",), build=lambda ctx: (tmp, []))    # 真模块在 Windows 上导入不了
            deployed = {}
            ssh = SimpleNamespace(sh=lambda cmd, **_: deployed.setdefault("rm", cmd), sync=lambda: None,
                                  deploy_path=lambda src, dst, skip=(), **_: deployed.update(skip=list(skip)))
            ctx = SimpleNamespace(ssh=ssh, installation=SimpleNamespace(mount_system=lambda: None))
            recorded = mock.patch("patches.system.macos12.impl.rootfs.deployed.record")
            fresh = mock.patch.object(data_volume, "check_layer")
            with mock.patch.dict(sys.modules, {f"{DEVICE}.impl.rootfs.ipados": impl}), recorded, fresh as check:
                check.side_effect = log.Die("已装")                # 装好的系统：什么都没写就停下
                with self.assertRaises(log.Die):
                    _patch_class(importlib.import_module(f"{DEVICE}.rootfs.ipados"))().apply(ctx)
                self.assertEqual(deployed, {})
                check.side_effect = None
                _patch_class(importlib.import_module(f"{DEVICE}.rootfs.ipados"))().apply(ctx)
            self.assertEqual(deployed["skip"], ["usr/libexec/a.entitlements"])
            self.assertIn("/mnt6/usr/libexec/a.entitlements", deployed["rm"])
            build_inputs.strip_sidecars(tmp)
            self.assertEqual(build_inputs.sidecars(tmp), [])
            self.assertTrue((Path(tmp) / "usr/share/own.entitlements").exists())

    def test_ipados_not_rerun_on_installed_system(self):
        """ipados 的层写 /Library/Preferences 等 firmlink 落点：不能让代码变化触发已装系统上的重跑。"""
        patch = _patch_class(importlib.import_module(f"{DEVICE}.rootfs.ipados"))()
        self.assertFalse(patchmod.checkpoint_declared(patch))
        self.assertTrue(patch.keep_stale_checkpoint)         # 改开关失败后改回去仍能跳过
        for name in ("jetsam", "finish", "ios_activation"):  # 断点内容固定：代码、开关怎么变都不会重跑
            other = _patch_class(importlib.import_module(f"{DEVICE}.rootfs.{name}"))()
            self.assertFalse(patchmod.checkpoint_declared(other) or other.settings, name)


if __name__ == "__main__":
    unittest.main()
