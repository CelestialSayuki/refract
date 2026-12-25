"""写设备前后的 state/ 备份：内容完整、能认出坏包、失败时停下、只删自己的旧包、不动 state/。不需要设备。"""
import os
import stat
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("REFRACT_DEVICE", "n56")

from core import log, state_backup, target


def put(root, rel, data=b"x"):
    path = os.path.join(root, *rel.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)
    return path


def snapshot(root):
    return {str(path.relative_to(root)): path.read_bytes() for path in Path(root).rglob("*") if path.is_file()}


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = os.path.join(tmp.name, "state", "dev")
        self.root = os.path.join(tmp.name, "backup")
        self.dest = os.path.join(self.root, "dev")
        put(self.state, "generation.json", b"{}")
        put(self.state, "E/T/volumes.json", b'{"systems": {}}')
        put(self.state, "E/T/IM4M.bin", b"im4m" * 1000)
        put(self.state, "E/T/donors/E/usr/f", b"donor")
        put(self.state, "sshramdisk/ramdisk", b"big")
        self.addCleanup(setattr, state_backup, "_started", False)
        for p in (mock.patch.object(target, "state_dir", lambda *a: self.state),
                  mock.patch.object(target, "current", lambda: "dev"),
                  mock.patch.dict(os.environ, {state_backup.DIR_ENV: self.root}),
                  mock.patch.object(log, "log")):
            p.start()
            self.addCleanup(p.stop)

    def create(self, label="before"):
        return state_backup.create(self.state, self.dest, label)


class Create(Base):
    def test_archive_restores_everything_and_leaves_state_alone(self):
        original = snapshot(self.state)
        path = self.create()
        self.assertEqual(snapshot(self.state), original)
        self.assertEqual(os.listdir(self.dest), [os.path.basename(path)])
        with tarfile.open(path) as tar:
            names = tar.getnames()
            self.assertEqual(tar.extractfile("state/E/T/IM4M.bin").read(), b"im4m" * 1000)
        self.assertEqual(names[0], state_backup.MANIFEST)
        self.assertIn("state/E/T/donors/E/usr/f", names)
        self.assertFalse([n for n in names if "sshramdisk" in n])

    @unittest.skipIf(os.name == "nt", "Windows 没有 POSIX 权限位与普通用户的软链接")
    def test_private_permissions_and_links(self):
        os.symlink("volumes.json", os.path.join(self.state, "E/T/link"))
        os.link(os.path.join(self.state, "E/T/IM4M.bin"), os.path.join(self.state, "E/T/hard"))
        path = self.create()
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(self.dest).st_mode), 0o700)
        with tarfile.open(path) as tar:
            self.assertEqual(tar.getmember("state/E/T/link").linkname, "volumes.json")
            self.assertTrue(tar.getmember("state/E/T/hard").isreg())
            self.assertTrue(tar.getmember("state/E/T/IM4M.bin").isreg())

    def test_unchanged_state_reuses_backup(self):
        first = self.create()
        self.assertEqual(self.create("after"), first)
        put(self.state, "E/T/volumes.json", b"changed")
        self.assertNotEqual(self.create("after"), first)
        self.assertEqual(len(state_backup.backups(self.dest)), 2)

    def test_damaged_backup_is_not_reused(self):
        first = self.create()
        with open(first, "r+b") as f:
            f.truncate(os.path.getsize(first) // 2)
        self.assertNotEqual(self.create(), first)

    def test_rejects_directory_inside_state(self):
        with self.assertRaises(state_backup.BackupError):
            state_backup.create(self.state, os.path.join(self.state, "backup"), "before")

    def test_full_disk(self):
        with mock.patch.object(state_backup.shutil, "disk_usage", return_value=mock.Mock(free=1)), \
                self.assertRaisesRegex(state_backup.BackupError, "空间不足"):
            self.create()
        self.assertEqual(state_backup.backups(self.dest), [])

    def test_change_while_archiving_is_detected(self):
        write = state_backup._write

        def racing(stream, source, entries):
            put(self.state, "E/T/volumes.json", b'{"systems": []}')      # 同样长度，内容不同
            write(stream, source, entries)
        with mock.patch.object(state_backup, "_write", racing), self.assertRaises(state_backup.BackupError):
            self.create()
        self.assertEqual(os.listdir(self.dest), [])

    def test_interrupt_leaves_no_partial(self):
        with mock.patch.object(state_backup, "_write", side_effect=KeyboardInterrupt), \
                self.assertRaises(KeyboardInterrupt):
            self.create()
        self.assertEqual(os.listdir(self.dest), [])

    def test_sudo_returns_ownership(self):
        with mock.patch.dict(os.environ, {"SUDO_UID": "501", "SUDO_GID": "20"}), \
                mock.patch.object(state_backup.os, "geteuid", lambda: 0, create=True), \
                mock.patch.object(state_backup.os, "chown", create=True) as chown:
            self.create()
        self.assertTrue(all(call.args[1:] == (501, 20) for call in chown.call_args_list))
        self.assertEqual([call.args[0] for call in chown.call_args_list[:2]], [self.root, self.dest])
        self.assertTrue(chown.call_args_list[2].args[0].endswith(".partial"))


class Prune(Base):
    def make(self, count):
        paths = []
        for i in range(count):
            put(self.state, "E/T/volumes.json", str(i).encode())
            paths.append(self.create())
            os.utime(paths[-1], (1000 + i, 1000 + i))
        return paths

    def test_keeps_recent_and_foreign_files(self):
        with mock.patch.object(state_backup, "KEEP", 2):
            paths = self.make(4)
            other = put(self.dest, "my-own-copy.tar.gz")
            state_backup.prune(self.dest)
        self.assertEqual(state_backup.backups(self.dest), paths[2:])
        self.assertTrue(os.path.exists(other))

    def test_keeps_last_backup_with_donors(self):
        with mock.patch.object(state_backup, "KEEP", 2):
            with_donors = self.make(2)
            os.remove(os.path.join(self.state, "E/T/donors/E/usr/f"))
            for i in range(3):
                put(self.state, "E/T/volumes.json", f"lost {i}".encode())
                os.utime(self.create(), (2000 + i, 2000 + i))
            state_backup.prune(self.dest)
        left = state_backup.backups(self.dest)
        self.assertEqual(len(left), 3)
        self.assertEqual(left[0], with_donors[1])


class Session(Base):
    def test_before_runs_once_and_after_only_follows_a_write(self):
        state_backup.after()
        self.assertEqual(state_backup.backups(self.dest), [])
        state_backup.before()
        put(self.state, "E/T/volumes.json", b"1")
        state_backup.before()
        self.assertEqual(len(state_backup.backups(self.dest)), 1)
        state_backup.after()
        self.assertEqual(len(state_backup.backups(self.dest)), 2)

    def test_failure_before_write_stops(self):
        with mock.patch.object(state_backup, "create", side_effect=PermissionError("拒绝访问")), \
                mock.patch("sys.stderr"), self.assertRaises(log.Die):
            state_backup.before()

    def test_failure_after_write_only_warns(self):
        state_backup.before()
        with mock.patch.object(state_backup, "create", side_effect=OSError("满了")), \
                mock.patch.object(log, "warn") as warn:
            state_backup.after()
        warn.assert_called_once()


if __name__ == "__main__":
    unittest.main()
