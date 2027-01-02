"""core.apfs_image：排好的镜像交给苹果的 apfs_invert 翻成卷，再用 fsck_apfs 查、逐个文件比对。"""
import io
import os
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from core import apfs_image, decmpfs

INVERT = "/System/Library/Filesystems/apfs.fs/Contents/Resources/apfs_invert"
RAW = ["hdiutil", "attach", "-nomount", "-imagekey", "diskimage-class=CRawDiskImage"]


def run(*cmd):
    return subprocess.run(cmd, check=True, capture_output=True, text=True).stdout


@unittest.skipUnless(sys.platform == "darwin" and os.path.exists(INVERT), "需要 macOS 的 apfs_invert")
class ImageTests(unittest.TestCase):
    def test_inverted_volume_matches_source(self):
        with tempfile.TemporaryDirectory() as work:
            work = Path(work)
            source, mount, disk = work / "source", work / "mount", work / "disk.raw"
            for path in (source / "目录/é", source / "many", mount):
                path.mkdir(parents=True)
            (source / "目录/é/空").write_bytes(b"")
            (source / "big").write_bytes(os.urandom(300_000))
            os.link(source / "big", source / "目录/hard")
            os.symlink("目录/é", source / "link")
            (source / "big").chmod(0o4755)
            for name in "nN_Tf", "kfTViSu":                     # 哈希相同
                (source / name).write_text(name)
            layer = work / "layer"
            (layer / "目录/new").mkdir(parents=True)
            (layer / "目录/new/file").write_text("layer")
            for n in range(600):
                (source / f"many/{n}").write_text(str(n))

            with open(disk, "wb") as f:
                f.truncate(256 << 20)
            whole = run(*RAW, str(disk)).split()[0]
            try:
                run("newfs_apfs", "-i", "-v", "System", whole)
            finally:
                run("hdiutil", "detach", whole)
            volume = bytearray(4096)                    # 只看大小写规则、inode 起点、角色
            struct.pack_into("<Q", volume, apfs_image.SB_INCOMPAT, apfs_image.CASE_INSENSITIVE)
            struct.pack_into("<Q", volume, apfs_image.NEXT_OBJ_ID_OFF, 0x0FFFFFFF00000010)
            image = apfs_image.Image(volume)
            paths = list(apfs_image.expand(source, sorted(os.listdir(source))))
            # 即使空目录不在文件列表里，它仍是一个 firmlink 落点。
            (source / "System/Volumes/Hardware").mkdir(parents=True)
            links = {"System/Volumes/Hardware": "System/Volumes/Hardware", "目录/é": "different/target"}
            # 另一棵树接进来（上级目录系统镜像里没有），其中一个文件换内容、一个不要
            extra, new = work / "extra", work / "patched"
            (extra / "lib").mkdir(parents=True)
            for name in ("cache", "kept", "skipped"):
                (extra / "lib" / name).write_text(name)
            (extra / "lib/cache").chmod(0o700)
            new.write_text("patched content")
            graft, replace = {"private/preboot/OS": str(extra)}, {"private/preboot/OS/lib/cache": str(new)}
            image.tree(source, paths, layer, firmlinks=links, graft=graft, replace=replace,
                       skip={"private/preboot/OS/lib/skipped"})
            owners = {name: struct.unpack_from("<II", value, 72) for (_, kind, *_), _, value in image.records
                      if kind == apfs_image.T_INODE for name in (b"new", b"file", b"big") if name + b"\0" in value}
            self.assertEqual(owners, {b"new": (0, 0), b"file": (0, 0), b"big": (os.getuid(), os.stat(source / "big").st_gid)})
            image.finish()

            out = run(*RAW, str(disk)).split()
            whole, slice_ = out[0], [word for word in out if word.endswith("s1")][-1]
            try:
                run("diskutil", "mount", "-mountPoint", str(mount), slice_)
                data = io.BytesIO()
                image.write_to(data, 0, image.size)
                (mount / "image").write_bytes(data.getvalue())
                run("diskutil", "unmount", slice_)
                run(INVERT, "-d", slice_[:-2], "-s", "1", "-n", "image")
                run("fsck_apfs", "-n", slice_[:-2].replace("/dev/", "/dev/r"))
                run("diskutil", "mount", "readOnly", "-mountPoint", str(mount), slice_)
                for path in paths:
                    want, got = os.lstat(source / path), os.lstat(mount / path)
                    self.assertEqual((want.st_mode, want.st_mtime_ns), (got.st_mode, got.st_mtime_ns), path)
                    self.assertGreaterEqual(got.st_ino, 0x0FFFFFFF00000010)
                    if (source / path).is_file():
                        self.assertEqual((source / path).read_bytes(), (mount / path).read_bytes(), path)
                self.assertEqual((mount / "目录/new/file").read_text(), "layer")
                grafted = mount / "private/preboot/OS/lib"
                self.assertEqual(sorted(os.listdir(grafted)), ["cache", "kept"])
                self.assertEqual((grafted / "cache").read_text(), "patched content")
                self.assertEqual((grafted / "kept").read_text(), "kept")
                old, got = os.stat(extra / "lib/cache"), os.stat(grafted / "cache")
                self.assertEqual((old.st_mode, old.st_mtime_ns), (got.st_mode, got.st_mtime_ns))
                self.assertEqual(os.stat(mount / "big").st_ino, os.stat(mount / "目录/hard").st_ino)
                self.assertEqual(os.readlink(mount / "link"), "目录/é")
                for src, dst in links.items():
                    self.assertTrue(os.lstat(mount / src).st_flags & apfs_image.SF_FIRMLINK)
                    self.assertEqual(decmpfs._xattr(mount / src, b"com.apple.fs.firmlink"), os.fsencode(dst) + b"\0")
                self.assertFalse(os.lstat(mount / "many").st_flags & apfs_image.SF_FIRMLINK)
            finally:
                run("hdiutil", "detach", "-force", whole)


if __name__ == "__main__":
    unittest.main()
