"""core/rootread：读不了的条目从第二份挂载取内容，属主仍取自原挂载。"""
import io
import os
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core import decmpfs, rootread


@unittest.skipIf(os.geteuid() == 0, "root 什么都读得了")
class RootReadTest(unittest.TestCase):
    def setUp(self):
        base = Path(tempfile.mkdtemp()).resolve()
        self.root, twin = base / "real", base / "twin"
        for top in (self.root, twin):
            (top / "etc").mkdir(parents=True)
            (top / "closed/sub").mkdir(parents=True)
            (top / "etc/open").write_bytes(b"open")
            (top / "etc/secret").write_bytes(b"secret")
            (top / "closed/sub/inner").write_bytes(b"inner")
        (self.root / "etc/secret").chmod(0)
        (twin / "etc/secret").chmod(0o4511)
        (twin / "closed/sub/inner").chmod(0o111)       # 属主自己也没有读权限
        (self.root / "closed").chmod(0)
        self.addCleanup((self.root / "closed").chmod, 0o700)
        patch = mock.patch.dict(rootread._TWINS, {str(self.root): str(twin)}, clear=True)
        patch.start()
        self.addCleanup(patch.stop)

    def test_walk_lists_closed_directories(self):
        tar, compressed = decmpfs.split_tree(self.root)
        self.assertEqual(set(tar), {".", "etc", "etc/open", "etc/secret", "closed", "closed/sub", "closed/sub/inner"})
        self.assertLess(tar.index("closed"), tar.index("closed/sub"))
        self.assertEqual(compressed, [])

    def test_tar_entries_keep_owner_and_content(self):
        out = io.BytesIO()
        with tarfile.open(fileobj=out, mode="w|") as archive:
            for rel in ("etc/secret", "closed", "closed/sub/inner"):
                self.assertTrue(rootread.denied(self.root / rel))
                rootread.add_to_tar(archive, self.root, rel)
        out.seek(0)
        with tarfile.open(fileobj=out) as archive:
            self.assertEqual(archive.extractfile("etc/secret").read(), b"secret")
            self.assertEqual(archive.extractfile("closed/sub/inner").read(), b"inner")
            self.assertTrue(archive.getmember("closed").isdir())
            self.assertEqual(archive.getmember("closed/sub/inner").uid, os.getuid())
            self.assertEqual(archive.getmember("closed/sub/inner").mode, 0o111)

    def test_outside_image_is_an_error(self):
        with mock.patch.object(rootread, "_TWINS", {}), mock.patch.object(rootread, "_mounted_image", return_value=None):
            with self.assertRaises(PermissionError):
                rootread.readable(self.root / "etc/secret")


if __name__ == "__main__":
    unittest.main()
