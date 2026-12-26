"""宿主只读源镜像的卸载，不操作真实磁盘。"""
import plistlib
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from core import dmg, log
from core.context import Context
from patches.device.s8000.ios16.impl.rootfs.images import mount_image


@patch.object(dmg, "LINUX", False)
class SourceMountTests(unittest.TestCase):
    def setUp(self):
        delay = patch.object(dmg.time, "sleep")
        delay.start()
        self.addCleanup(delay.stop)
        mounted = patch.object(dmg.os.path, "ismount", return_value=False)
        self.mounted = mounted.start()
        self.addCleanup(mounted.stop)
        self.point = "/tmp/mounts/cryptex_app"
        self.source = "/tmp/app.dmg"
        self.busy = subprocess.CalledProcessError(
            2, ["hdiutil", "detach", self.point], output=b"mounted crypted dmg is in use",
            stderr=b"resource busy")

    def info(self, source=None, writable=False, extra=()):
        image = {"image-path": source or self.source, "writeable": writable,
                 "system-entities": [{"mount-point": p} for p in (self.point, *extra)]}
        return Mock(stdout=plistlib.dumps({"images": [image]}))

    def test_only_idle_readonly_source_can_retry(self):
        idle = Mock(returncode=1, stdout=b"", stderr=b"")
        busy = subprocess.CalledProcessError(2, "hdiutil", stderr="資源忙碌中".encode())
        detached = Mock(stdout=plistlib.dumps({"images": []}))
        with patch.object(subprocess, "run", side_effect=[busy]*3 + [self.info(), idle, Mock(), detached]) as run:
            dmg.detach(self.point, source=self.source, retry_busy=True)
        self.assertEqual(run.call_args_list[-2].args[0], ["hdiutil", "detach", "-force", self.point])
        self.assertEqual(run.call_args.args[0], ["hdiutil", "info", "-plist"])

    def test_transient_busy_does_not_force(self):
        with patch.object(subprocess, "run", side_effect=[self.busy, Mock()]) as run, \
                patch.object(dmg, "attachments", side_effect=[[("disk1", [])], []]) as images:
            dmg.detach(self.point, source=self.source, retry_busy=True)
        self.assertEqual(images.call_count, 2)
        self.assertTrue(all("-force" not in c.args[0] for c in run.call_args_list))

    def test_successful_command_is_not_enough(self):
        for mounted, devices in [(True, []), (False, [("disk1", [])])]:
            self.mounted.return_value = mounted
            with patch.object(subprocess, "run"), patch.object(dmg, "attachments", return_value=devices):
                with self.assertRaisesRegex(RuntimeError, "残留"):
                    dmg.detach(self.point, source=self.source)

    def test_spotlight_alone_does_not_block_force(self):
        spotlight = Mock(returncode=0, stdout=b"p126\ncmds\nf33\np300\ncmdworker_shared\nf9\n", stderr=b"")
        detached = Mock(stdout=plistlib.dumps({"images": []}))
        with patch.object(subprocess, "run", side_effect=[self.busy]*3 + [self.info(), spotlight, Mock(), detached]) as run:
            dmg.detach(self.point, source=self.source, retry_busy=True)
        self.assertEqual(run.call_args_list[-2].args[0], ["hdiutil", "detach", "-force", self.point])
        self.assertIn("+c", run.call_args_list[-3].args[0])

    def test_refuse_force_when_busy_uncertain_or_different(self):
        for response in ([self.info(writable=True)], [self.info(source="/tmp/other.dmg")],
                         [self.info(extra=["/tmp/other"])],
                         [self.info(), Mock(returncode=0, stdout=b"p126\ncmds\nf33\np500\nctar\nf4\n", stderr=b"")],
                         [self.info(), Mock(returncode=0, stdout=b"p126\ncmds\nf33\np500\n", stderr=b"")],
                         [self.info(), Mock(returncode=0, stdout=b"open file", stderr=b"")],
                         [self.info(), Mock(returncode=1, stdout=b"", stderr=b"error")]):
            with patch.object(subprocess, "run", side_effect=[self.busy]*3 + response) as run:
                with self.assertRaisesRegex(RuntimeError, "拒绝强制卸载"):
                    dmg.detach(self.point, source=self.source, retry_busy=True)
                self.assertFalse(any("-force" in c.args[0] for c in run.call_args_list))
        with patch.object(subprocess, "run", side_effect=self.busy) as run:
            with self.assertRaises(subprocess.CalledProcessError):
                dmg.detach(self.point, source=self.source)
            self.assertEqual(run.call_count, 1)

    def test_invalid_source_also_checks_detach(self):
        with tempfile.TemporaryDirectory() as folder:
            ctx = Context("n66-ios16", workdir=folder)
            with patch.object(ctx, "rootfs_dmg", return_value=self.source), \
                    patch.object(dmg, "reusable", return_value=None), \
                    patch.object(dmg, "attach", return_value=folder), \
                    patch.object(dmg, "detach") as detach:
                with self.assertRaises(log.Die):
                    ctx.mount_rootfs("n66")
                detach.assert_called_once_with(ctx.wk("mounts/n66"), source=self.source, retry_busy=True)

    def test_every_owned_source_mount_retries_when_busy(self):
        # 原机 rootfs（"n66"）等不在 os / cryptex 名单里的源镜像，同样要在忙碌时重试。
        with tempfile.TemporaryDirectory() as folder:
            ctx = Context("n66-ios16", workdir=folder)
            for key in ("n66", "j71s_os", "something_new"):
                point = f"/tmp/mounts/{key}"
                ctx._source_mounts[key] = (point, f"/tmp/{key}.dmg")
                ctx._owned_source_mounts[point] = f"/tmp/{key}.dmg"
            with patch.object(dmg, "detach") as detach:
                ctx.close_source_mounts()
            self.assertEqual(len(detach.call_args_list), 3)
            self.assertTrue(all(c.kwargs["retry_busy"] for c in detach.call_args_list))

    def test_cleanup_continues_and_is_not_repeated(self):
        with tempfile.TemporaryDirectory() as folder:
            ctx = Context("n66-ios16", workdir=folder)
            ctx._source_mounts["n66"] = ("borrowed", "borrowed")
            with patch.object(ctx, "derived", return_value=self.source), \
                    patch.object(dmg, "attachments", return_value=[]), \
                    patch.object(dmg, "owners_on", return_value=True), \
                    patch.object(dmg, "attach", side_effect=lambda path, point, **kw: point):
                os_root = mount_image(ctx, "os")
                app = mount_image(ctx, "cryptex_app")
            with patch.object(dmg, "detach", side_effect=[self.busy, None]) as detach, \
                    patch("core.context.log.die", wraps=log.die) as die:
                ctx.hold_source_mounts = 1
                ctx.close_source_mounts()
                detach.assert_not_called()
                ctx.hold_source_mounts = 0
                with self.assertRaises(log.Die):
                    ctx.close_source_mounts()
                ctx.close_source_mounts()
                self.assertEqual([c.args[0] for c in detach.call_args_list], [str(app), str(os_root)])
                self.assertEqual(detach.call_args_list[0].kwargs["source"], self.source)
                self.assertTrue(detach.call_args_list[0].kwargs["retry_busy"])
                self.assertTrue(detach.call_args_list[1].kwargs["retry_busy"])
                self.assertIn("resource busy", die.call_args.args[0])
            self.assertFalse(ctx._source_mounts or ctx._owned_source_mounts)
