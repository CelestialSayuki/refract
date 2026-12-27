"""在线更新：比较规则（Data 上改过的不动、命令变了就停），和设备小工具的换上 / 退回（中途断了也要能接着做）。"""
import hashlib
import os
import platform
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

from core import online
from core.online import DATA, Item, Recorder

LINKS = ["/Library", "/private/var"]


def item(text, mode=0o644):
    return Item(text.encode(), mode)


class PlanTests(unittest.TestCase):
    def plan(self, items, present, before=None, commands=None):
        return online.plan(items, commands or {}, before, present, LINKS)

    def test_system_files_follow_the_device(self):
        same, other = item("a"), item("b")
        p = self.plan({"/usr/a": same, "/usr/b": other, "/usr/c": other}, {"/usr/a": same.print(), "/usr/b": item("old").print()})
        self.assertEqual({k: v[0] for k, v in p.change.items()}, {"/usr/b": "replace", "/usr/c": "create"})

    def test_mode_alone_is_a_change(self):
        p = self.plan({"/usr/a": item("a", 0o4755)}, {"/usr/a": item("a", 0o755).print()})
        self.assertEqual(p.change["/usr/a"][0], "replace")

    def test_data_files_the_user_may_have_changed_are_kept(self):
        new, old, user = item("new"), item("old"), item("user")
        paths = ("/Library/x", "/private/var/x", DATA + "/x")
        items = dict.fromkeys(paths, new)
        self.assertEqual(self.plan(items, dict.fromkeys(paths, old.print())).kept, sorted(paths))          # 没有上次的记录
        before = {"files": dict.fromkeys(paths, old.print()), "commands": {}}
        self.assertEqual(self.plan(items, dict.fromkeys(paths, user.print()), before).kept, sorted(paths))
        self.assertEqual(self.plan(items, {}, before).kept, sorted(paths))                                 # 用户删掉的
        self.assertEqual(set(self.plan(items, dict.fromkeys(paths, old.print()), before).change), set(paths))
        before["files"] = dict.fromkeys(paths, new.print())                                                # 没有新东西：不提
        p = self.plan(items, dict.fromkeys(paths, user.print()), before)
        self.assertEqual((p.change, p.kept), ({}, []))

    def test_files_no_longer_installed_are_removed_only_if_untouched(self):
        old = item("old")
        before = {"files": {"/usr/a": old.print(), "/usr/b": old.print(), "/usr/c": old.print()}, "commands": {}}
        p = self.plan({}, {"/usr/a": old.print(), "/usr/b": item("user").print()}, before)
        self.assertEqual((p.change, p.kept), ({"/usr/a": ("delete", None)}, ["/usr/b"]))

    def test_changed_commands_need_the_ramdisk(self):
        before = {"files": {}, "commands": {"p": ["1 mkdir"], "q": ["2 x"]}}
        self.assertEqual(self.plan({}, {}, before, {"p": ["1 mkdir"], "q": ["3 y"], "r": ["4 z"]}).ramdisk, ["q", "r"])
        self.assertEqual(self.plan({}, {}, before, {"p": ["1 mkdir"], "q": ["2 x"]}).ramdisk, [])


class RecorderTests(unittest.TestCase):
    def setUp(self):
        self.asked = []
        self.session = Recorder(lambda command: self.asked.append(command) or b"yes\n")

    def test_written_files(self):
        s = self.session
        s.sh("umask 022; cat > /mnt6/Library/a.plist && /usr/sbin/chown 0:0 /mnt6/Library/a.plist && chmod 600 /mnt6/Library/a.plist", data=b"x")
        s.sh("cat > /mnt7/b", data=b"y")
        self.assertEqual((s.items["/Library/a.plist"].mode, s.items[DATA + "/b"].read(), s.commands), (0o600, b"y", []))

    def test_questions_go_to_the_running_system_and_nothing_else_does(self):
        s = self.session
        self.assertEqual(s.sh('test -e "/mnt6/usr/x" && echo yes || true'), b"yes\n")
        s.sh('cat "/mnt7/y"')
        self.assertEqual(self.asked, ['test -e "/usr/x" && echo yes || true', f'cat "{DATA}/y"'])
        for command in ('cat "/mnt6/a" > /mnt6/b', "rm -rf /mnt6/x", 'test -e "/mnt6/$(rm x)" && echo yes || true; rm y',
                        "dd if=/dev/zero of=/dev/rdisk0s1 bs=1 count=1", "/usr/sbin/ioreg -l; reboot"):
            s.sh(command)
            self.assertEqual(s.commands[-1], command)
        self.assertEqual(len(self.asked), 2)

    def test_layers_owners_and_special_modes(self):
        with tempfile.TemporaryDirectory() as root:
            Path(root, "usr/bin").mkdir(parents=True)
            Path(root, "usr/bin/login").write_text("x")
            Path(root, "usr/bin/login").chmod(0o755)
            Path(root, "usr/bin/skip").write_text("x")
            os.symlink("login", Path(root, "usr/bin/l"))
            self.session.deploy_layer(root, skip={"usr/bin/skip"})
        s = self.session
        self.assertEqual(sorted(s.items), ["/usr/bin/l", "/usr/bin/login"])
        self.assertEqual(s.items["/usr/bin/l"].print(), "l login")
        s.sh('/usr/sbin/chown 0:4 "/mnt6/usr/bin/login" && /bin/chmod 4755 "/mnt6/usr/bin/login"')
        s.sh('chmod 700 /mnt6/usr/bin && chmod 4711 /mnt6/usr/bin/login')
        self.assertEqual((s.items["/usr/bin/login"].mode, len(s.commands)), (0o4711, 1))
        s.items["/usr/bin/login"].mode, s.commands[:] = 0o4755, []
        self.assertEqual((s.items["/usr/bin/login"].gid, s.items["/usr/bin/login"].mode, s.commands), (4, 0o4755, []))


@unittest.skipUnless(platform.system() == "Darwin" and platform.machine() == "arm64", "要 Apple Silicon 的 Mac")
class ToolTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.box = tempfile.TemporaryDirectory()
        cls.tool = str(Path(cls.box.name, "tool"))
        source = Path(__file__).resolve().parents[1] / "tools/refract-online.c"
        subprocess.run(["clang", "-O1", str(source), "-o", cls.tool], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.box.cleanup()

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(dir=self.box.name))
        for name in ("new", "old", "sys"):
            (self.dir / name).mkdir()
        rows = []
        for n, (action, before, after) in enumerate((("replace", "A", "a"), ("create", None, "b"), ("delete", "C", None), ("replace", "D", "d"))):
            target, new, old = (self.dir / d / str(n) for d in ("sys", "new", "old"))
            if before:
                target.write_text(before)
            if after:
                new.write_text(after)
            rows.append(f"{action}\t{target}\t{new}\t{old}\n")
        self.rows = rows
        self.list = self.dir / "list"
        self.list.write_text("".join(rows))

    def run_tool(self, *args, data=b""):
        return subprocess.run([self.tool, *map(str, args)], input=data, capture_output=True, check=True).stdout

    def state(self):
        return [(self.dir / "sys" / str(n)).read_text() if (self.dir / "sys" / str(n)).exists() else None for n in range(4)]

    BEFORE, AFTER = ["A", None, "C", "D"], ["a", "b", None, "d"]

    def test_commit_and_rollback_can_both_be_repeated(self):
        for command, want in (("commit", self.AFTER), ("commit", self.AFTER), ("rollback", self.BEFORE), ("rollback", self.BEFORE)):
            self.run_tool(command, self.list)
            self.assertEqual(self.state(), want)

    def test_interrupted_at_every_step(self):
        """在每一步之后断开：接着跑到底是新的，退回是旧的。"""
        for steps in range(5):
            for finish, want in (("commit", self.AFTER), ("rollback", self.BEFORE)):
                with self.subTest(steps=steps, finish=finish):
                    self.setUp()
                    part = self.dir / "part"
                    part.write_text("".join(self.rows[:steps]))
                    self.run_tool("commit", part)
                    if steps < 4 and "delete" not in self.rows[steps] and "create" not in self.rows[steps]:
                        os.link(self.dir / "sys" / str(steps), self.dir / "old" / str(steps))     # 备份做了，还没换
                    self.run_tool(finish, self.list)
                    self.assertEqual(self.state(), want)

    def test_missing_new_file_stops(self):
        (self.dir / "new/1").unlink()
        with self.assertRaises(subprocess.CalledProcessError):
            self.run_tool("commit", self.list)
        self.run_tool("rollback", self.list)
        self.assertEqual(self.state(), self.BEFORE)

    def test_hash_matches_the_local_print(self):
        path = self.dir / "sys/0"
        path.chmod(0o4755)
        os.symlink("x y", self.dir / "sys/l")
        out = self.run_tool("hash", data=b"".join(f"{self.dir}/sys/{n}".encode() + b"\0" for n in ("0", "l", "none"))).split(b"\0")
        s = path.stat()
        self.assertEqual(out[0].decode(), f"f 4755 {s.st_uid} {s.st_gid} 1 {hashlib.sha256(b'A').hexdigest()}")
        self.assertTrue(out[1].decode().startswith("l ") and out[1].decode().endswith(" x y"))
        self.assertEqual(out[2], b"-")

    def test_patching_a_large_file(self):
        block = online.BLOCK
        old = bytearray(os.urandom(5 * block + 100))
        for size in (len(old), len(old) + 3 * block, 2 * block + 7):
            new = bytearray((bytes(old) + os.urandom(4 * block))[:size])
            new[block + 5] ^= 1
            source, target = self.dir / "big", self.dir / "big.new"
            source.write_bytes(old)
            prints = self.run_tool("blocks", source, block)
            stream, sent = b"", 0
            for i in range(0, size, block):
                part = bytes(new[i:i + block])
                n = i // block
                if hashlib.sha256(part).digest()[:16] != prints[16 * n:16 * n + 16]:
                    stream += struct.pack("<QI", i, len(part)) + part
                    sent += 1
            self.run_tool("patch", source, target, size, data=stream)
            self.assertEqual((target.read_bytes(), source.read_bytes()), (bytes(new), bytes(old)))
            if size == len(old):
                self.assertEqual(sent, 1)


if __name__ == "__main__":
    unittest.main()
