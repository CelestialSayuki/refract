"""N66 原厂 SCRD 帧与激活服务恢复。只用本地内核缓存和临时卷。"""
from hashlib import sha256
from pathlib import Path
import plistlib
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from core import log
from core.context import Context, REPO
from core.host import tool_issue
from core.patch import select
from core.test_n66 import LocalShell, config, put
from core.tools import Tools
from patches.device.n66.ios16.impl.kc import sep_credential as scrd
from patches.device.n66.ios16.impl.rootfs import stock_activation as stock
from patches.lib.kernel import Kernel


class ScrdTests(unittest.TestCase):
    def test_sep_does_not_select_legacy_uik(self):
        for enabled in (False, True):
            t = config()
            if not enabled:
                t["features"].remove("sep")
            plan = select(t)
            self.assertEqual(scrd.PATCH_ID in {p.id for p in plan["kc"]}, enabled)
            self.assertNotIn("rootfs.activation", {p.id for p in plan["rootfs"]})
            self.assertIn("rootfs.n66_resources", {p.id for p in plan["rootfs"]})

    def test_native_and_host_profiles_and_final_image(self):
        with TemporaryDirectory() as folder:
            ctx = Context(config(), workdir=folder)
            ctx.driver_work = Path(folder)
            if tool_issue(str(Path(REPO, ctx.t["tools"]["img4"]))):
                self.skipTest("没有本机可用的 img4")
            for model in ("n66", "j71s"):
                src = Path(ctx.derived_root, ctx.t["derived"][model + "_kernel"])
                if not src.is_file():
                    self.skipTest(f"缺少 {model} 内核缓存")
                Tools(ctx).img4_extract(src, ctx.driver_work / (model + ".raw"))
            source = ctx.driver_work / "j71s.raw"
            original = Kernel(source)
            addr, text = scrd.code(original)
            offset = original.offset(addr, len(text))
            out = scrd.apply(ctx, source)
            scrd.verify(out)
            self.assertEqual(ctx.patch_reports[scrd.PATCH_ID]["request"], 4)
            result = out.read_bytes()
            self.assertEqual(len(result), len(original.data))
            self.assertTrue(result[:offset] == original.data[:offset])
            end = offset + len(text)
            self.assertTrue(result[end:] == original.data[end:])
            changed = {i & ~3 for i, (a, b) in enumerate(zip(text, result[offset:end])) if a != b}
            self.assertEqual(changed, {row[0] for row in scrd.WORDS})
            with self.assertRaises(ValueError):
                scrd.framed(result[offset:end])
            with self.assertRaises(ValueError):
                scrd.verify(source)
            with self.assertRaises(ValueError):
                scrd.apply(ctx, ctx.driver_work / "n66.raw")


class StockActivationTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.rd = LocalShell(root)
        self.ctx = SimpleNamespace(t=config(), ssh=self.rd, install_images={"os": root / "source"})
        self.source = root / "source" / stock.PATH
        self.daemon = root / stock.DAEMON[1:]
        self.library = root / stock.LIBRARY[1:]
        for path, data, module, key in (
            (self.source, b"original", stock, "SOURCE_SHA256"),
            (self.daemon, b"old", stock, "OLD_DAEMON"),
            (self.library, b"library", stock, "OLD_LIBRARY"),
        ):
            put(path, data, executable=True)
            replacement = patch.object(module, key, sha256(data).hexdigest())
            replacement.start()
            self.addCleanup(replacement.stop)

    def test_resume_with_existing_resources_checkpoint(self):
        self.ctx.patch_plan = select(self.ctx.t)
        self.ctx.patch_reports = {}
        step = next(p for p in self.ctx.patch_plan["rootfs"] if p.id == "rootfs.n66_resources")
        put(self.rd.root / "mnt6/System/Library/CoreServices/SystemVersion.plist",
            plistlib.dumps({"ProductBuildVersion": "20H392"}))
        with patch.object(step, "files", return_value={}):
            step.validate_checkpoint(self.ctx)
            self.assertEqual(self.ctx.patch_reports[step.id]["mobileactivationd"], "restored")
            step.validate_checkpoint(self.ctx)
            self.assertEqual(self.ctx.patch_reports[step.id]["mobileactivationd"], "stock")

    def test_restore_once(self):
        self.assertTrue(stock.restore(self.ctx))
        self.assertEqual(self.daemon.read_bytes(), b"original")
        self.assertEqual(self.daemon.stat().st_mode & 0o777, 0o755)
        self.assertFalse(self.library.exists())
        self.rd.commands.clear()
        self.assertFalse(stock.restore(self.ctx))
        self.assertFalse(any("rm " in c or "mv " in c for c in self.rd.commands))

    def test_resumes_after_daemon_was_restored(self):
        self.daemon.write_bytes(b"original")
        self.source.unlink()
        self.assertTrue(stock.restore(self.ctx))
        self.assertFalse(self.library.exists())

    def test_reject_unknown_before_writing(self):
        for path in (self.daemon, self.library, self.source):
            with self.subTest(path=path):
                saved = path.read_bytes()
                path.write_bytes(b"unrecognized")
                with self.assertRaises(ValueError):
                    stock.restore(self.ctx)
                self.assertEqual(path.read_bytes(), b"unrecognized")
                path.write_bytes(saved)
                self.assertEqual(self.daemon.read_bytes(), b"old")
                self.assertEqual(self.library.read_bytes(), b"library")

    def test_wrong_mount_and_link(self):
        self.rd.mounts = b"/dev/disk0s1s1 on /mnt6 (apfs, local)\n"
        with self.assertRaises(log.Die):
            stock.restore(self.ctx)
        self.rd.mounts = b"/dev/disk0s1s8 on /mnt6 (apfs, local)\n"
        self.library.unlink()
        self.library.symlink_to(self.source)
        with self.assertRaises(RuntimeError):
            stock.restore(self.ctx)
        self.assertEqual(self.daemon.read_bytes(), b"old")
        self.assertTrue(self.library.is_symlink())

    def test_short_upload_preserves_both_files(self):
        self.rd.deploy_path = lambda src, dest: put(self.rd.root / dest[1:], b"short")
        with self.assertRaises(ValueError):
            stock.restore(self.ctx)
        self.assertEqual(self.daemon.read_bytes(), b"old")
        self.assertEqual(self.library.read_bytes(), b"library")
        self.assertEqual(list(self.daemon.parent.iterdir()), [self.daemon])


if __name__ == "__main__":
    unittest.main()
