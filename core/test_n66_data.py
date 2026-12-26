"""N66 独立 Data 的本地回归。所有 SSH 和块设备操作均为模拟。"""
from contextlib import redirect_stderr
import io
import json
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from core import log, slots_device, target
from core.apfs import Apfs, BS, NAME_OFF, FS_FLAGS_OFF, ROLE_OFF, UUID_OFF
from core.flow import Flow
from core.installation import IndependentInstallation, bind_volumes, restore_layout
from core.ramdisk import Ramdisk
from patches.device.n66.ios16 import boot_history
from patches.device.s8000.ios16 import hooks


BASE = b"/dev/md0 on / (hfs, local)\n/dev/disk0s1s3 on /mnt7 (apfs, local)\n"
DATA = b"/dev/disk0s1s9 on /mnt3 (apfs, local, protect)\n"


class DataTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(redirect_stderr(io.StringIO()))
        t = target.load("n66-ios16")
        t.update(volumes={}, data_protection="encrypted")
        self.ctx = ctx = SimpleNamespace(t=t, wk=Path(tmp.name).joinpath, tool=Mock(),
                                         slot=dict(id="16-1", system=8, data=9,
                                                   names=dict(system="System16-1", data="Data16-1")))
        bind_volumes(ctx, 8, 9)
        ctx.hook = lambda name, *args: getattr(hooks, name)(ctx, *args)
        self.rd = ctx.ssh = Ramdisk(ctx)
        self.rd.sh = Mock()
        ctx.installation = IndependentInstallation(ctx)
        self.apfs = Apfs(ctx)
        self.native = {i: self.volume(i, "native", role=r, encrypted=i == 2)
                       for i, r in ((1, 1), (2, 64), (3, 256), (6, 16))}
        self.system = self.volume(8, "System16-1")
        self.data = self.volume(9, "Data16-1", encrypted=True)

    def volume(self, index, name, role=0, encrypted=False):
        block = bytearray(BS)
        struct.pack_into("<4sI", block, 32, b"APSB", index - 1)
        struct.pack_into("<256s", block, NAME_OFF, name.encode())
        struct.pack_into("<H", block, ROLE_OFF, role)
        struct.pack_into("<Q", block, FS_FLAGS_OFF, int(not encrypted))
        block[UUID_OFF:UUID_OFF + 16] = bytes([index])*16
        return index, index + 100, self.apfs.with_checksum(block)

    def test_reserved_volumes_blocked_before_any_command(self):
        conf = target.load("n66-ios16")
        self.assertEqual(conf["default_placement"], "new")
        self.assertEqual(set(conf["data_protection_modes"]), {"encrypted", "none"})
        for index in conf["slices"].values():
            with self.assertRaises(log.Die):
                bind_volumes(self.ctx, 8, index)
            for fn in (slots_device.wipe_slice, slots_device.delete_slice):
                with self.assertRaises(log.Die):
                    fn(self.ctx, self.rd, index)
        self.rd.sh.assert_not_called()

    def test_keep_preflight_precedes_volume_or_checkpoint_changes(self):
        flow = Flow.__new__(Flow)
        flow.ctx, flow.rd = self.ctx, self.rd
        flow._clear_checkpoints = Mock()
        for keep, data in ((True, self.volume(9, "Data16-1")), (False, self.data),
                           (True, self.volume(9, "Data16-1", role=64, encrypted=True))):
            self.ctx.keep_data = keep
            with patch.object(Apfs, "volumes", return_value=[*self.native.values(), self.system, data]), \
                    patch.object(slots_device, "delete_slice") as delete, \
                    patch.object(slots_device, "wipe_slice") as wipe, self.assertRaises(log.Die):
                flow._slot_prepare_volumes()
            delete.assert_not_called()
            wipe.assert_not_called()
        flow._clear_checkpoints.assert_not_called()
        self.rd.sh.assert_not_called()

    def test_new_volume_requires_live_sep_no_automatic_load(self):
        self.rd.verify_ramdisk = Mock()
        self.rd.sh.return_value = b"ping failed\nrc=5\n"
        with self.assertRaises(log.Die):
            hooks.before_volume_changes(self.ctx, self.native, False)
        self.assertEqual(self.rd.sh.call_count, 1)
        self.assertIn("seputil --ping", self.rd.sh.call_args.args[0])

    def test_protected_newfs_checks_readback(self):
        for volume in (self.volume(9, "Data16-1"), self.data):
            self.apfs._latest_nxsb = Mock(return_value=b"nx")
            self.apfs.volume_capacity = Mock(return_value=100)
            self.apfs.volumes = Mock(side_effect=[[self.system], [self.system, volume]])
            self.rd.sh.reset_mock()
            if volume == self.data:
                self.assertEqual(self.apfs.append_volume("Data16-1", encrypted=True, index=9), volume)
            else:
                with self.assertRaises(log.Die):
                    self.apfs.append_volume("Data16-1", encrypted=True, index=9)
            self.rd.sh.assert_called_once_with("/sbin/newfs_apfs -A -P -o fsindex=8 -v Data16-1 /dev/disk0s1", timeout=180)

    def test_uuid_matches_selected_slot_and_mode_only(self):
        ctx = self.ctx
        for value in ("0"*32, "", 3):
            with self.assertRaises(log.Die):
                hooks.data_created(ctx, 9, value)
        hooks.data_created(ctx, 9, "09"*16)
        ctx.installation.save_layout()
        layout = json.loads(ctx.wk("layout.json").read_text())
        for changes in (dict(slot_id="16-2"), dict(data_protection="none")):
            hooks.restore_layout(ctx, {**layout, **changes})
            self.assertIsNone(ctx.n66_new_data)
        restore_layout(ctx)
        hooks.volumes_selected(ctx, self.system, self.data)
        self.assertEqual(ctx.n66_new_data, ctx.n66_selected_data)
        hooks.data_created(ctx, 9, "ff"*16)
        with self.assertRaises(log.Die):
            hooks.volumes_selected(ctx, self.system, self.data)

    def test_failed_protect_mount_has_no_plain_fallback(self):
        self.rd.sh.side_effect = [BASE, b"ok\nrc=0\n", BASE, log.Die(1)]
        with self.assertRaises(log.Die):
            self.ctx.installation.mount_data()
        self.ctx.installation.close()
        self.assertEqual(self.rd.sh.call_count, 4)
        self.assertEqual(self.rd.sh.call_args.args[0], "/sbin/mount_apfs -o protect /dev/disk0s1s9 /mnt3")

    def test_protected_mount_must_be_owned(self):
        self.rd.sh.return_value = BASE + DATA
        with self.assertRaises(log.Die):
            self.ctx.installation.mount_data()
        self.rd.sh.assert_called_once_with("/sbin/mount")
        self.rd.sh.side_effect = [BASE, b"ok\nrc=0\n", BASE, b"", BASE + DATA, BASE + DATA, b""]
        for _ in range(2):
            self.assertEqual(self.ctx.installation.mount_data(), "/mnt3")
        self.ctx.installation.close()
        self.assertEqual(self.rd.sh.call_args.args[0], "/sbin/umount /mnt3")

    def test_diagnostic_uses_only_readonly_protect(self):
        self.rd.sh.side_effect = [b"ok\nrc=0\n", BASE, BASE, b"", BASE + DATA.replace(b"local", b"local, read-only"),
                                  b"16-1", b"present", b""]
        boot_history.check_data(self.rd, 9, "16-1", protected=True)
        cmds = [c.args[0] for c in self.rd.sh.call_args_list]
        self.assertEqual(cmds[3], "/sbin/mount_apfs -o ro,protect /dev/disk0s1s9 /mnt3")
        self.assertEqual(cmds[-1], "/sbin/umount /mnt3")
        for cmd in cmds:
            self.assertNotRegex(cmd, r"/mnt7|--load|gigalocker|cat .*systembag")

    def test_preflight_checks_bag_before_writes_without_consuming_uuid(self):
        self.ctx.n66_selected_data = self.ctx.n66_new_data = "09" * 16
        self.ctx.installation.save_layout = Mock()
        for state in (b"present", b"nodir", b"nofile", b"empty", b"pending", b"link", b"invalid"):
            self.rd.sh.side_effect = [b"ok\nrc=0\n", BASE, BASE, b"",
                                      BASE + DATA.replace(b"local", b"local, read-only"),
                                      b"missing", state, b""]
            if state in (b"present", b"nodir", b"nofile"):
                hooks.before_rootfs_changes(self.ctx)
            else:
                with self.assertRaises(log.Die):
                    hooks.before_rootfs_changes(self.ctx)
            self.assertEqual(self.rd.sh.call_args.args[0], "/sbin/umount /mnt3")
            self.assertEqual(self.ctx.n66_new_data, "09"*16)
        self.ctx.installation.save_layout.assert_not_called()

    def test_protected_mount_must_report_protect_after_success(self):
        plain = DATA.replace(b", protect", b"")
        self.rd.sh.side_effect = [BASE, b"ok\nrc=0\n", BASE, b"", BASE + plain]
        with self.assertRaises(log.Die):
            self.ctx.installation.mount_data()
        self.assertNotIn("/mnt3", self.ctx.installation.mounted)
        self.rd.sh.side_effect = [b"ok\nrc=0\n", BASE, BASE, b"",
                                  BASE + plain.replace(b"local", b"local, read-only"), b""]
        with self.assertRaises(log.Die):
            boot_history.check_data(self.rd, 9, "16-1", protected=True)
        self.assertEqual(self.rd.sh.call_args.args[0], "/sbin/umount /mnt3")

    def test_native_panic_summary_excludes_unrelated_and_unknown_roots(self):
        self.rd.sh.side_effect = [
            b"panic-full-2026-12-26-101112.ips\npanic-full-2026-12-26-110000.ips\nunsafe",
            json.dumps(dict(kernel="Darwin Kernel Version 21.6.0", panicString="private")).encode(),
            json.dumps(dict(kernel="Darwin Kernel Version 21.6.0",
                            panicString="panic(cpu 0): test\nBoot args: rd=disk0s1s1\nprivate")).encode()]
        with redirect_stderr(io.StringIO()) as output:
            boot_history._report_native_panics(self.rd)
        self.assertIn("101112.ips", output.getvalue())
        self.assertNotIn("private", output.getvalue())
        self.assertNotIn("unsafe", self.rd.sh.call_args.args[0])

    def test_native_panic_rejects_ramdisk_and_secondary_system(self):
        for root, major, match in (("disk0s1s1", 21, True), ("md0", 21, False),
                                    ("disk1s8", 22, False), ("disk0s1s1", 22, False)):
            report = {"kernel": f"Darwin Kernel Version {major}.6.0",
                      "panicString": f"panic(cpu 0): test\nBoot args: rd={root}"}
            line = boot_history.panic_line(json.dumps(report), "disk0s1s1")
            self.assertEqual(line is not None, match)

    def test_native_metadata_only_never_calls_sep_or_mount_apfs(self):
        self.apfs.volumes = Mock(return_value=list(self.native.values()))
        self.rd.sh.return_value = BASE
        boot_history.check_native(self.rd, self.apfs, metadata_only=True)
        self.rd.sh.assert_called_once_with("/sbin/mount")
