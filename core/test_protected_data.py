"""加密 Data 卷建卷回读和挂载参数。仅使用模拟的块设备和 SSH。"""
import os
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

os.environ.setdefault("REFRACT_DEVICE", "n56")

from core import log
from core.apfs import Apfs, BS, FS_FLAGS_OFF, NAME_OFF
from core.ramdisk import Ramdisk


class ProtectedDataTests(unittest.TestCase):
    def setUp(self):
        self.rd = Ramdisk.__new__(Ramdisk)
        self.rd.sh = Mock()
        self.rd._before_rw_mount = Mock()
        self.base = b"/dev/md0 on / (hfs, local)\n"

    def test_failure_never_retries_unprotected(self):
        for ro, options in ((True, "ro,protect"), (False, "protect")):
            with self.subTest(ro=ro):
                self.rd.sh.reset_mock()
                self.rd.sh.side_effect = [self.base, log.Die(1)]
                with self.assertRaises(log.Die):
                    self.rd.mount_install_volume(9, "/mnt5", ro=ro, protected=True)
                self.assertEqual(self.rd.sh.call_count, 2)
                self.rd.sh.assert_called_with(f"/sbin/mount_apfs -o {options} /dev/disk0s1s9 /mnt5")
        self.rd._before_rw_mount.assert_called_once_with(9)

    def test_existing_mount_must_match_device_and_options(self):
        mount = b"/dev/disk0s1s9 on /mnt5 (apfs, local, read-only, protect)\n"
        for wrong in (mount.replace(b", protect", b""), mount.replace(b", read-only", b""),
                      mount.replace(b"s9 ", b"s8 "), mount.replace(b"mnt5", b"mnt6"),
                      mount + mount, mount + b"devfs on /mnt5/dev (devfs, local)"):
            self.rd.sh.return_value = self.base + wrong
            with self.subTest(wrong=wrong), self.assertRaises(log.Die):
                self.rd.mount_install_volume(9, "/mnt5", ro=True, protected=True)
        self.rd.sh.return_value = self.base + mount
        self.rd.mount_install_volume(9, "/mnt5", ro=True, protected=True)
        self.assertTrue(all(call.args == ("/sbin/mount",) for call in self.rd.sh.call_args_list))
        self.rd._before_rw_mount.assert_not_called()

    def test_encrypted_creation_checks_actual_superblock(self):
        apfs = Apfs(SimpleNamespace(ssh=self.rd, wk=str))
        apfs._latest_nxsb = Mock(return_value=b"nx")
        apfs.volume_capacity = Mock(return_value=100)
        block = bytearray(BS)
        struct.pack_into("<4sI", block, 32, b"APSB", 8)
        block[NAME_OFF:NAME_OFF + 4] = b"Data"
        valid = apfs.with_checksum(block)
        struct.pack_into("<Q", block, FS_FLAGS_OFF, 1)
        for sb in (apfs.with_checksum(block), valid[:-1] + b"x", valid):
            volume = (9, 10, sb)
            apfs.volumes = Mock(side_effect=[[], [volume]])
            if sb == valid:
                self.assertEqual(apfs.append_volume("Data", encrypted=True, index=9), volume)
            else:
                with self.assertRaises(log.Die):
                    apfs.append_volume("Data", encrypted=True, index=9)
            self.assertIn("newfs_apfs -A -P ", self.rd.sh.call_args.args[0])
