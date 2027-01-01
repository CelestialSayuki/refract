"""refract-firmlinks --mark / --raw：给旧版 APFS 离线设 firmlink，用苹果的 fsck_apfs 和驱动核对。"""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from core import decmpfs
from core.apfs_image import SF_FIRMLINK
from core.test_apfs_image import RAW, run

SOURCE = Path(__file__).resolve().parent.parent / "patches/system/macos12/rootfs/refract-firmlinks.c"
NAME, MARK = b"com.apple.fs.firmlink", b"com.apple.fs-firmlink"


@unittest.skipUnless(sys.platform == "darwin", "需要 macOS 的 APFS")
class RawFirmlinkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.tool = f"{cls.temp.name}/tool"
        run("clang", "-Wall", "-Wextra", "-Werror", "-fsanitize=address,undefined", str(SOURCE), "-o", cls.tool)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def setUp(self):
        self.work = tempfile.TemporaryDirectory()
        self.addCleanup(self.work.cleanup)
        self.disk, self.mount = Path(self.work.name) / "disk.raw", Path(self.work.name) / "mnt"
        self.mount.mkdir()
        with open(self.disk, "wb") as f:
            f.truncate(256 << 20)
        whole = run(*RAW, str(self.disk)).split()[0]
        try:
            run("newfs_apfs", "-e", "-v", "System", whole)
        finally:
            run("hdiutil", "detach", whole)

    def attached(self, work, check=False):
        out = run(*RAW, str(self.disk)).split()
        slice_ = [word for word in out if word.endswith("s1")][-1]
        try:
            if check:
                run("fsck_apfs", "-n", slice_[:-2].replace("/dev/", "/dev/r"))
            run("diskutil", "mount", "-mountPoint", str(self.mount), slice_)
            result = work()
            run("diskutil", "unmount", slice_)
            return result
        finally:
            run("hdiutil", "detach", "-force", out[0])

    def raw(self, index=1):
        return subprocess.run([self.tool, "--raw", str(self.disk), str(index)], capture_output=True, text=True)

    def test_marked_directories_become_firmlinks(self):
        links = {f"/dir/{n}": f"目标/{'x' * (n % 90)}{n}" for n in range(700)}        # 值长短不一，属性会落在节点的第一条

        def fill():
            (self.mount / "usr/share").mkdir(parents=True)
            (self.mount / "usr/share/firmlinks").write_text("".join(f"{a}\t{b}\n" for a, b in links.items()))
            for n in range(700):
                (self.mount / f"dir/{n}").mkdir(parents=True)
                (self.mount / f"dir/{n}/file").write_text(str(n))
                (self.mount / f"plain/{n}").mkdir(parents=True)
            os.chmod(self.mount / "dir/5", 0o1775)
            return run(self.tool, str(self.mount), "--mark")

        def check():
            out = run(self.tool, str(self.mount), "--verify")
            for path, target in links.items():
                where = self.mount / path[1:]
                self.assertEqual(decmpfs._xattr(where, NAME), target.encode() + b"\0")
                self.assertIsNone(decmpfs._xattr(where, MARK))
                self.assertEqual(sorted(os.listdir(where)), ["file"])
            self.assertEqual(os.stat(self.mount / "dir/5").st_mode & 0o7777, 0o1775)
            self.assertFalse(any(os.lstat(self.mount / f"plain/{n}").st_flags & SF_FIRMLINK for n in range(700)))
            return out

        self.assertIn("firmlinks: 700 marked, 0 failed", self.attached(fill))
        done = self.raw()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("firmlinks: 700 set, 0 failed", done.stdout)
        self.assertIn("firmlinks: 700 verified, 0 failed", self.attached(check, check=True))
        before = self.disk.read_bytes()
        self.assertIn("改了 0 块", self.raw().stdout)                                 # 重跑不再改
        self.assertEqual(before, self.disk.read_bytes())

    def test_refuses_without_touching(self):
        def fill():
            (self.mount / "dir").mkdir()
            run("xattr", "-w", "com.apple.fs-z", "1", str(self.mount / "dir"))
            return None
        self.attached(fill)
        before = self.disk.read_bytes()
        self.assertEqual(self.raw().returncode, 1)                                    # 没有标记过的
        self.assertEqual(self.raw(2).returncode, 1)                                   # 没有这个卷
        self.assertEqual(before, self.disk.read_bytes())
        self.attached(lambda: run("xattr", "-wx", MARK.decode(), "7800", str(self.mount / "dir")))
        before = self.disk.read_bytes()
        self.assertIn("夹在中间", self.raw().stderr)
        self.assertEqual(before, self.disk.read_bytes())


if __name__ == "__main__":
    unittest.main()
