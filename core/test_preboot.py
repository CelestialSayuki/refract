import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from core import llb, log
from core.installation import IndependentInstallation
from core.ramdisk import Ramdisk
from core.preboot import _roots


def sample(ecid=1, suffix=b""):
    body = (b"\x16\x04IM4M\x16\x04ECID\x02\x01" + bytes([ecid]) +
            b"\x16\x04CHIP\x02\x03\x00\x80\x00\x16\x04BORD\x02\x01\x06" + suffix)
    return b"\x30\x82" + len(body).to_bytes(2, "big") + body


class PrebootTest(unittest.TestCase):
    def setUp(self):
        self.ctx = SimpleNamespace(t={"device": {"id": "n66", "chip": 0x8000, "board": 6},
                                      "slices": {"preboot": 6}})
        self.rd = Mock(device_ecid="01")
        self.reader = llb.Llb(self.ctx, self.rd)
        self.dirs = b"00000000-0000-0000-0000-000000000000\n" + b"A" * 96 + b"\n"

    def test_real_shell_active_hash(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp, "Preboot volume")
            active = "F" * 96
            (root / active / "System/Library/Caches").mkdir(parents=True)
            (root / "other").mkdir()
            (root / "active").write_bytes(active.encode() + b"\0\n")
            self.rd.sh.side_effect = lambda cmd: subprocess.check_output(["/bin/sh", "-c", cmd])
            self.assertEqual(_roots(self.rd, str(root)), [str(root / active)])

    def test_active_cache_ticket(self):
        active = b"A" * 96
        self.rd.sh.side_effect = [b"", active, self.dirs, sample()]
        self.assertEqual(self.reader._native_ticket(), sample())
        self.assertEqual(self.rd.sh.call_args.args[0],
                         f"cat /mnt5/{active.decode()}/System/Library/Caches/apticket.der")

    def test_firmware_ticket_without_active(self):
        self.rd.sh.side_effect = [b"", b"", b"B" * 96, b"", sample()]
        self.assertEqual(self.reader._native_ticket(), sample())
        self.assertTrue(self.rd.sh.call_args.args[0].endswith("/usr/standalone/firmware/apticket.der"))

    def test_existing_mount(self):
        self.rd.sh.side_effect = [b"/dev/disk0s1s6 on /mnt6 (apfs)",
                                  b"", self.dirs, sample(2), b"", b"", sample()]
        self.assertEqual(self.reader._native_ticket(), sample())
        self.rd.mount_install_volume.assert_not_called()
        self.rd.umount.assert_not_called()
        self.assertIn("cat /mnt6/", self.rd.sh.call_args.args[0])

    def test_sep_fallback(self):
        self.rd.sh.side_effect = [b"", b"", self.dirs.splitlines()[0], b"", b"", b"img4"]
        with patch.object(self.reader, "_im4m", return_value=sample()) as extract:
            self.assertEqual(self.reader._native_ticket(), sample())
            extract.assert_called_once_with(b"img4", optional=True)
        self.rd.mount_install_volume.assert_called_once_with(6, "/mnt5", ro=True)
        self.rd.umount.assert_called_once_with("/mnt5")

    def test_conflict_keeps_old_file(self):
        self.rd.sh.side_effect = [b"", b"", self.dirs, sample(), sample(suffix=b"x")]
        with tempfile.TemporaryDirectory() as tmp, patch.object(llb.target, "generation_dir", return_value=tmp):
            path = Path(tmp, "IM4M.bin")
            path.write_bytes(b"old")
            with self.assertRaises(log.Die):
                self.reader.extract_im4m()
            self.assertEqual(path.read_bytes(), b"old")

    def test_missing(self):
        self.rd.sh.side_effect = [b"", b"", b""]
        with self.assertRaises(log.Die):
            self.reader._native_ticket()
        self.rd.umount.assert_called_once_with("/mnt5")


class SepSessionTest(unittest.TestCase):
    def setUp(self):
        ctx = SimpleNamespace(t={"device": {"id": "n66"}, "ramdisk_port": 2223, "slices": {"xart": 3, "preboot": 6},
                                 "mounts": {"native": 1, "system_b": 8}}, tool=Mock())
        self.rd = Ramdisk(ctx)
        self.rd.mount_install_volume = Mock()
        self.rd.umount = Mock()
        self.rd.build_sep_firmware = Mock()
        run = patch("core.ramdisk.subprocess.run")
        sleep = patch("core.ramdisk.time.sleep")
        self.run = run.start()
        self.addCleanup(run.stop)
        self.sleep = sleep.start()
        self.addCleanup(sleep.stop)
        snapshot = patch("core.ramdisk.device_identity.iphone_usb_snapshot", return_value=None)
        self.snapshot = snapshot.start()
        self.addCleanup(snapshot.stop)
        self.failed = self.reply(b"ping failed\nrc=1\n")
        self.ok = self.reply(b"ok\nrc=0\n")
        self.reset = self.reply(b"", 255, b"kex_exchange_identification: read: Connection reset by peer")
        self.xart = self.reply(b"/dev/disk0s1s3 on /mnt7 (apfs, local)\n")
        self.preboot = [self.failed, self.xart, self.xart, self.reply(), self.xart, self.reply(b"active-dir"),
                        self.reply(b"active-dir\n"), self.reply(b"yes")]

    @staticmethod
    def reply(out=b"", rc=0, err=b""):
        return subprocess.CompletedProcess([], rc, out, err)

    def commands(self):
        return [call.args[0][-1] for call in self.run.call_args_list]

    def test_sep_load(self):
        self.run.side_effect = self.preboot + [self.reply(), self.ok, self.ok]
        self.rd.require_sep()
        self.assertIn("--load /mnt5/active-dir/", self.commands()[-3])
        self.assertEqual(self.commands().count("/usr/libexec/seputil --gigalocker-init"), 1)
        self.assertFalse(any("mount_apfs" in command for command in self.commands()))
        self.rd.umount.assert_called_once_with("/mnt5")
        self.sleep.assert_not_called()

    def test_fresh_xart_mounted_before_init_and_load(self):
        root = self.reply(b"root_device on / (hfs, local, read-only)\n")
        self.run.side_effect = [self.failed, root, self.reply(b"xART"), self.reply(), self.xart,
                                self.reply()] + self.preboot[4:] + [self.reply(), self.ok, self.ok]
        self.rd.require_sep()
        cmds = self.commands()
        init = cmds.index("/usr/libexec/seputil --gigalocker-init")
        self.assertLess(cmds.index("/sbin/mount_apfs /dev/disk0s1s3 /mnt7"), init)
        self.assertLess(init, next(i for i, cmd in enumerate(cmds) if "--load" in cmd))
        self.assertNotIn("/sbin/umount /mnt7", cmds)
        self.rd.umount.assert_called_once_with("/mnt5")

    def test_running_sep_skips_mount_and_init(self):
        self.run.side_effect = [self.reply(b"rc=0"), self.ok]
        self.rd.require_sep()
        self.assertEqual(len(self.commands()), 2)
        self.assertTrue(all("--ping" in cmd for cmd in self.commands()))

    def test_xart_conflict_or_init_failure_stops_load(self):
        root = self.reply(b"root_device on / (hfs, local, read-only)\n")
        for prefix in ([self.reply(b"truncated")],
                       [self.reply(b"/dev/disk0s1s9 on /mnt7 (apfs, local)")],
                       [self.reply(b"/dev/disk0s1s3 on /mnt2 (apfs, local)")],
                       [self.reply(b"/dev/disk0s1s3 on /mnt7 (apfs, local, read-only)")],
                       [root, self.reply(b"Data")], [self.xart, root],
                       [self.xart, self.xart, self.reply(b"", 1, b"init failed")]):
            self.run.reset_mock()
            self.run.side_effect = [self.failed] + prefix
            with self.subTest(prefix=prefix), self.assertRaises(log.Die):
                self.rd.require_sep()
            self.assertFalse(any("--load" in c or "umount" in c or "mount_apfs" in c for c in self.commands()))
        self.rd.build_sep_firmware.assert_not_called()

    def test_data_cleanup_only_owns_verified_new_mount(self):
        ctx = self.rd.ctx
        ctx.ssh = self.rd
        ctx.t["mounts"]["data_b"] = 9
        ctx.t["data_protection"] = "none"
        good = self.reply(self.xart.stdout + b"/dev/disk0s1s9 on /mnt3 (apfs, local)\n")
        wrong = self.reply(self.xart.stdout + b"/dev/disk0s1s2 on /mnt3 (apfs, local)\n")
        for prefix in ([wrong], [self.xart, wrong], [good],
                       [self.reply(good.stdout + b"devfs on /mnt3/dev (devfs, local)")]):
            self.run.reset_mock()
            self.run.side_effect = prefix
            installation = IndependentInstallation(ctx)
            if prefix == [good]:
                self.assertEqual(installation.mount_data(), "/mnt3")
            else:
                with self.assertRaises(log.Die):
                    installation.mount_data()
            installation.close()
            self.assertEqual(self.commands(), ["/sbin/mount"] * len(prefix))
        self.rd.mount_install_volume.reset_mock()
        self.run.side_effect = [self.xart, good, good, self.reply()]
        installation = IndependentInstallation(ctx)
        self.assertEqual(installation.mount_data(), "/mnt3")
        self.assertEqual(installation.mount_data(), "/mnt3")
        installation.close()
        self.rd.mount_install_volume.assert_called_once_with(9, "/mnt3", ro=False, protected=False)
        self.assertEqual(self.commands()[-1], "/sbin/umount /mnt3")
        self.assertNotIn("/sbin/umount /mnt7", self.commands())

    def test_staging_does_not_touch_xart_or_unverified_mount(self):
        wrong = self.reply(self.xart.stdout + b"/dev/disk0s1s6 on /mnt6 (apfs, local)\n")
        self.run.side_effect = [self.xart, wrong]
        with patch.object(self.rd, "_deploy_file") as deploy, self.assertRaises(log.Die):
            self.rd._load_sep_from(__file__)
        deploy.assert_not_called()
        self.assertEqual(self.commands(), ["/sbin/mount", "/sbin/mount"])

    def test_preboot_on_system_mount_stops_before_init(self):
        from patches.lib.systembag import ensure_systembag
        ctx = self.rd.ctx
        ctx.ssh = Mock()
        ctx.t["mounts"]["data_b"] = 9
        ctx.ssh.sh.return_value = (self.xart.stdout + b"/dev/disk0s1s9 on /mnt3 (apfs, local)\n"
                                   b"/dev/disk0s1s6 on /mnt6 (apfs, local)\n")
        with self.assertRaises(log.Die):
            ensure_systembag(ctx, artifacts={})
        ctx.ssh.require_sep.assert_not_called()
        ctx.ssh.sh.assert_called_once_with("/sbin/mount")

    def test_n66_marker_and_data_check_use_mnt3(self):
        from core.slots import DATA_MARKER
        from core.slots_device import write_data_marker
        from patches.lib.systembag import ensure_systembag
        ctx = self.rd.ctx
        ctx.ssh = Mock()
        ctx.t["mounts"]["data_b"] = 9
        mounts = self.xart.stdout + b"/dev/disk0s1s9 on /mnt3 (apfs, local)\n/dev/disk0s1s8 on /mnt6 (apfs, local)\n"
        ctx.ssh.sh.side_effect = [mounts, b"present", b""]
        ensure_systembag(ctx, artifacts={})
        write_data_marker(ctx.ssh, "16-1", "/mnt3")
        cmds = [call.args[0] for call in ctx.ssh.sh.call_args_list]
        self.assertIn("cd /mnt3", cmds[-2])
        self.assertIn("keybags/systembag.kb", cmds[-2])
        self.assertIn("/mnt3" + DATA_MARKER, cmds[-1])
        self.assertFalse(any("/mnt7" in c for c in cmds))
        with self.assertRaises(ValueError):
            write_data_marker(ctx.ssh, "16-1", "/mnt3/..")
        with self.assertRaises(log.Die):
            ensure_systembag(ctx, force=True)
        ctx.ssh.sh.side_effect = [mounts, b"nodir"]
        with self.assertRaises(log.Die):
            ensure_systembag(ctx)
        ctx.ssh.require_sep.assert_not_called()
        ctx.ssh.deploy_path.assert_not_called()

    def test_delayed_ping_does_not_reload(self):
        self.run.side_effect = self.preboot + [self.reply(), self.failed, self.failed, self.ok, self.ok]
        self.rd.require_sep()
        self.assertEqual(sum("--load" in cmd for cmd in self.commands()), 1)
        self.assertEqual(self.sleep.call_count, 2)
        self.rd.build_sep_firmware.assert_not_called()

    def test_ping_reply_and_subsequent_ssh_reset_are_distinct(self):
        self.run.side_effect = self.preboot + [self.reply(), self.failed, self.reset]
        with patch("core.ramdisk.log.log") as messages, self.assertRaises(log.Die) as failure:
            self.rd.require_sep()
        self.assertTrue(any("加载后第 1 次 ping" in call.args[0] and "设备返回 ping failed" in call.args[0]
                            for call in messages.call_args_list))
        self.assertIn("加载后第 2 次 ping", failure.exception.message)
        self.assertIn("SSH 返回 255", failure.exception.message)
        self.assertEqual(sum("--load" in cmd for cmd in self.commands()), 1)
        self.rd.build_sep_firmware.assert_not_called()

    @patch("core.ramdisk.sys.platform", "darwin")
    def test_disconnected_cleanup_preserves_primary_error(self):
        from core.flow import Flow
        self.snapshot.side_effect = [{"port": "session"}, {}]
        self.run.side_effect = self.preboot + [self.reply(), self.reset, self.reset]
        proxy = self.rd._proxy = Mock()
        proxy.poll.return_value = None
        ctx = SimpleNamespace(ssh=self.rd, close_source_mounts=Mock())
        ctx.installation = IndependentInstallation(ctx)
        ctx.installation.mounted = ["/mnt6", "/mnt3"]
        flow = SimpleNamespace(ctx=ctx, rd=self.rd)
        with patch("core.log.warn") as warn, self.assertRaises(log.Die) as failure:
            try:
                try:
                    self.rd.require_sep()
                finally:
                    ctx.installation.close()
            finally:
                Flow.close(flow)
        self.assertIn("加载后第 1 次 ping", failure.exception.message)
        self.assertEqual(self.commands().count("/sbin/umount /mnt3"), 1)
        self.assertNotIn("/sbin/umount /mnt7", self.commands())
        self.assertEqual(ctx.installation.mounted, ["/mnt6", "/mnt3"])
        self.assertTrue(any("看不到 iPhone" in c.args[0] and "2223" in c.args[0] for c in warn.call_args_list))
        self.assertTrue(any("未确认卸载" in c.args[0] for c in warn.call_args_list))
        ctx.close_source_mounts.assert_called_once()
        proxy.terminate.assert_called_once()
        self.assertIsNone(self.rd._proxy)

    def test_standalone_unmount_failure_still_fails_and_allows_later_cleanup(self):
        installation = IndependentInstallation(SimpleNamespace(ssh=self.rd))
        installation.mounted = ["/mnt6", "/mnt3"]
        self.run.side_effect = [self.reply(), self.reset, self.reply()]
        with self.assertRaises(log.Die):
            installation.close()
        self.assertEqual(installation.mounted, ["/mnt6"])
        installation.close()
        self.assertEqual(installation.mounted, [])

    def test_unknown_ping_failure_stops_before_load(self):
        self.run.side_effect = [self.reply(b"unexpected error\nrc=1\n")]
        with self.assertRaises(log.Die) as failure:
            self.rd.require_sep()
        self.assertIn("unexpected error", failure.exception.message)
        self.rd.mount_install_volume.assert_not_called()

    def test_legacy_nonzero_ping_response(self):
        self.rd.ctx.t["device"]["id"] = "n56"
        self.run.side_effect = [self.reply(b"ok\nrc=1\n")] * 2
        self.rd.require_sep()
        self.assertEqual(self.run.call_count, 2)

    def test_remote_error_or_truncated_marker_never_means_ready(self):
        for raw in (b"rc=127", b"rc=1", b"ok\nrc=", b"rc=0\ntruncated", b"rc=999",
                    b"error rc=0", b"ping failed\nrc=137"):
            with self.subTest(raw=raw), self.assertRaises(log.Die):
                self.run.side_effect = [self.reply(raw)]
                self.rd.require_sep()
        self.rd.mount_install_volume.assert_not_called()
        self.rd.build_sep_firmware.assert_not_called()

    def test_transport_failure_wins_over_success_marker(self):
        self.run.side_effect = [self.reply(b"ok\nrc=0\n", 255, b"Connection reset by peer")]
        with self.assertRaises(log.Die) as failure:
            self.rd.require_sep()
        self.assertIn("SSH 返回 255", failure.exception.message)
        self.assertEqual(self.run.call_count, 1)

    def test_final_check_catches_disconnect_after_silent_command_exit(self):
        self.run.side_effect = self.preboot + [self.reply(), self.reply(b"\nrc=0\n"), self.reset]
        with self.assertRaises(log.Die) as failure:
            self.rd.require_sep()
        self.assertIn("最终确认", failure.exception.message)
        self.assertEqual(sum("--load" in cmd for cmd in self.commands()), 1)

    def test_reset_never_means_ready_or_missing_firmware(self):
        for prefix in ([], self.preboot[:-1], self.preboot, self.preboot + [self.reply()],
                       self.preboot + [self.reply()] + [self.failed] * 6):
            with self.subTest(step=len(prefix)):
                self.run.side_effect = prefix + [self.reset]
                with self.assertRaises(log.Die) as failure:
                    self.rd.require_sep()
                self.assertIn("Connection reset by peer", failure.exception.message)
                self.rd.build_sep_firmware.assert_not_called()

    def test_staging_mount_query_reset_never_attempts_remount(self):
        self.run.side_effect = [self.reset]
        with self.assertRaises(log.Die) as failure:
            self.rd._load_sep_from(__file__)
        self.assertIn("Connection reset by peer", failure.exception.message)
        self.assertEqual(self.commands(), ["/sbin/mount"])

    def test_empty_mount_table_stops_staging(self):
        self.run.side_effect = [self.reply()]
        with self.assertRaises(log.Die):
            self.rd._load_sep_from(__file__)
        self.assertEqual(self.commands(), ["/sbin/mount"])

    def test_empty_ping_is_not_a_response(self):
        for prefix in ([], self.preboot + [self.reply()], self.preboot + [self.reply(), self.failed]):
            with self.subTest(step=len(prefix)), patch("core.log.log") as messages:
                self.run.side_effect = prefix + [self.reply(b" \n")]
                with self.assertRaises(log.Die) as failure:
                    self.rd.require_sep()
                self.assertIn("输出为空", failure.exception.message)
                self.assertFalse(any("已响应" in call.args[0] for call in messages.call_args_list))
                self.rd.build_sep_firmware.assert_not_called()

    def test_preboot_timeout_does_not_submit_another_load(self):
        self.run.side_effect = self.preboot + [self.reply()] + [self.failed] * 15
        with self.assertRaises(log.Die) as failure:
            self.rd.require_sep()
        self.assertIn("连续 15 次", failure.exception.message)
        self.assertEqual(sum("--load" in cmd for cmd in self.commands()), 1)
        self.rd.build_sep_firmware.assert_not_called()
        self.assertEqual(self.sleep.call_count, 14)
