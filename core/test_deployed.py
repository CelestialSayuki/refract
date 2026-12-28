"""重跑 rootfs 补丁时只写变了的文件，后面补丁写过的不碰。"""
import shutil
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from core.flow import Flow
from core.ramdisk import Ramdisk
from patches.system.macos12.rootfs.data_volume import BOOT_UTIL, BOOT_UTIL_ORIG
from patches.system.macos12.rootfs.macos_userland import MacosUserland


class Layer:
    role, resumable, settings, checkpoint_version = "overlay", True, None, ""

    def __init__(self, tmp, name):
        self.id, self.root, self.code = name, tmp / name, "1"
        self.root.mkdir()

    def files(self, **files):
        for name, text in files.items():
            path = self.root / "usr" / name
            path.parent.mkdir(exist_ok=True)
            path.write_text(text)

    def replaces(self, ctx):
        return {str(p.relative_to(self.root)) for p in self.root.rglob("*") if p.is_file()}

    def apply(self, ctx):
        Ramdisk.deploy_layer(ctx.ssh, str(self.root))


class Deploy(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.device, self.sent, self.cut = {}, [], None
        ctx = types.SimpleNamespace(wk=lambda name: str(self.tmp / name), t={}, deployed=None)
        ctx.ssh = types.SimpleNamespace(ctx=ctx, deploy_path=self.send)
        self.a, self.b = Layer(self.tmp, "a"), Layer(self.tmp, "b")
        self.flow = Flow.__new__(Flow)
        self.flow.ctx, self.flow.sel = ctx, {"rootfs": [self.a, self.b]}
        self.a.files(one="1", two="2", shared="a")
        self.b.files(shared="b")

    def send(self, root, dest, uid, gid, skip):
        for path in sorted(p for p in Path(root).rglob("*") if p.is_file()):
            name = str(path.relative_to(root))
            if name in skip:
                continue
            if path.name == self.cut:
                raise ConnectionError
            self.device[path.name] = path.read_text()
            self.sent.append(path.name)

    def run_patches(self):
        self.sent.clear()
        with mock.patch("core.patch.code_digest", side_effect=lambda p, tools=True: p.code), mock.patch("core.log.log"):
            self.flow._run_patches(["overlay", "finalize"])
        return self.sent

    def test_only_changed(self):
        self.assertEqual(self.run_patches(), ["one", "shared", "two", "shared"])
        self.a.files(two="3")
        self.a.code = "2"
        self.assertEqual(self.run_patches(), ["two"])
        self.assertEqual(self.device, {"one": "1", "two": "3", "shared": "b"})

    def test_checkpoints_cleared_writes_all(self):
        self.run_patches()
        self.flow._clear_checkpoints()
        self.assertEqual(self.run_patches(), ["one", "shared", "two", "shared"])

    def test_interrupted_write_is_resumed(self):
        self.run_patches()
        self.a.files(one="x", two="y")
        self.a.code, self.cut = "2", "two"
        with self.assertRaises(ConnectionError):
            self.run_patches()
        self.a.files(one="1", two="2")                       # 改回去：设备上的 one 已经是新的，不能当成没变
        self.a.code, self.cut = "3", None
        self.run_patches()
        self.assertEqual(self.device, {"one": "1", "two": "2", "shared": "b"})

    def test_later_patch_without_record_keeps_its_file(self):
        self.run_patches()
        for record in (self.tmp / ".checkpoints").glob("*.files"):
            record.unlink()
        self.a.code = "2"
        self.assertEqual(self.run_patches(), ["one", "two"])
        self.assertEqual(self.device["shared"], "b")

    def test_both_rerun_later_one_wins(self):
        self.run_patches()
        self.a.files(shared="a2")
        self.a.code = self.b.code = "2"
        self.assertEqual(self.run_patches(), ["shared", "shared"])
        self.assertEqual(self.device["shared"], "b")


class BootUtil(unittest.TestCase):
    def deploy(self, wrapped):
        with tempfile.TemporaryDirectory() as tmp:
            util = Path(tmp) / BOOT_UTIL
            util.parent.mkdir(parents=True)
            util.write_bytes(b"new")
            ssh = mock.Mock()
            ssh.sh.side_effect = lambda c: (b"yes\n" if wrapped else b"") if c.startswith("test") else b"old"
            ctx = types.SimpleNamespace(ssh=ssh, mount_userland=lambda: tmp, installation=mock.Mock())
            userland = "patches.system.macos12.rootfs.userland."
            with mock.patch(userland + "build", return_value=Path(tmp)), mock.patch(userland + "special_modes", return_value=[]):
                MacosUserland().apply(ctx)
            return ssh, str(util)

    def test_wrapper_not_overwritten(self):
        ssh, util = self.deploy(wrapped=True)
        self.assertEqual(ssh.deploy_layer.call_args.kwargs["skip"], {BOOT_UTIL})
        ssh.deploy_path.assert_called_once_with(util, f"/mnt6/{BOOT_UTIL_ORIG}")

    def test_first_install(self):
        ssh, _ = self.deploy(wrapped=False)
        self.assertFalse(ssh.deploy_layer.call_args.kwargs["skip"])
        ssh.deploy_path.assert_not_called()


if __name__ == "__main__":
    unittest.main()
