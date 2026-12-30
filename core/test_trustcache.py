import json
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from unittest.mock import patch

from core.trustcache import TrustCache


def table(version, rows):
    size = {1: 2, 2: 4}[version]
    return (struct.pack("<I", version) + bytes(16) + struct.pack("<I", len(rows))
            + b"".join(bytes([h]) * 20 + bytes([kind]).ljust(size, b"\0") for h, kind in rows))


class KeepDeployedTests(unittest.TestCase):
    """改了代码还没 patch-rootfs 就 build：设备上的旧文件要继续被信任，否则进不了系统。"""

    def setUp(self):
        from core import flow as flowmod
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        (self.tmp / ".checkpoints").mkdir()
        self.marker = self.tmp / ".checkpoints/rootfs.x"
        (self.tmp / "boot_TC.img4").write_bytes(table(1, [(3, 2)]))       # 上一份启动包信任 3
        self.raw = self.tmp / "new.raw"
        self.raw.write_bytes(table(1, [(5, 2)]))
        self.patch = mock.Mock(id="rootfs.x", role="overlay", settings=None, checkpoint_version="v1", resumable=True)
        self.flow = flowmod.Flow.__new__(flowmod.Flow)
        self.flow.ctx = mock.Mock(wk=lambda name: str(self.tmp / name), t={})
        self.flow.sel = {"rootfs": [self.patch]}
        for p in (mock.patch.object(flowmod.img4, "extract", side_effect=lambda data: data),
                  mock.patch("core.patch.code_digest", side_effect=lambda p, tools=True: "now" if tools else "notools")):
            p.start()
            self.addCleanup(p.stop)

    def trusted(self):
        return Path(self.flow._keep_deployed(str(self.raw))).read_bytes()

    def test_old_entries_kept_new_wins(self):
        for version in (1, 2):
            merged, kept = TrustCache.keep(table(version, [(2, 2), (5, 2)]), table(version, [(2, 1), (3, 2), (9, 1)]))
            self.assertEqual((merged, kept), (table(version, [(2, 2), (3, 2), (5, 2), (9, 1)]), 2))

    def test_kept_until_patch_rootfs_catches_up(self):
        both = table(1, [(3, 2), (5, 2)])
        self.assertEqual(self.trusted(), both)                            # 没跑过
        self.marker.write_text("v1|code=old")
        self.assertEqual(self.trusted(), both)
        self.flow._run_patches(["overlay"])
        self.patch.apply.assert_called_once()
        self.assertEqual(self.trusted(), table(1, [(5, 2)]))

    def test_files_an_online_update_can_restore_stay_trusted(self):
        """更新 → build → 启动 → 退回 → 再启动：旧文件（7）一直在 TrustCache 里，退回以后再 build 也在。"""
        from core.online import ROLLBACK_TC
        self.marker.write_text("v1|code=now")
        self.assertEqual(self.trusted(), table(1, [(5, 2)]))
        (self.tmp / ROLLBACK_TC).write_bytes(table(1, [(7, 2)]))
        self.assertEqual(self.trusted(), table(1, [(5, 2), (7, 2)]))
        self.marker.write_text("online-rollback")
        self.assertEqual(self.trusted(), table(1, [(3, 2), (5, 2), (7, 2)]))

    def test_skipped_old_checkpoint_still_counts_as_old(self):
        for old in ("v1", "v1|code=notools"):
            self.marker.write_text(old)
            for _ in range(2):
                self.flow._run_patches(["overlay"])
                self.assertEqual(self.trusted(), table(1, [(3, 2), (5, 2)]), old)
        self.patch.apply.assert_not_called()

    def test_boot_rebuilds_only_trustcache_after_patching(self):
        """patch-rootfs 换了设备上的文件，直接 boot 也要重建 TrustCache，否则新文件不被信任、进不了系统。"""
        current = {n: "same" for n in self.flow.COMPONENTS}
        for n in current:
            (self.tmp / f"boot_{n}.img4").write_bytes(b"x")
            setattr(self.flow, "_build_" + n.lower(), mock.Mock())
        (self.tmp / "boot.json").write_text(json.dumps({"inputs": current}))
        self.flow.ctx.t, self.flow.ctx.patch_reports = {"name": "x", "mounts": {}, "bootargs": "", "os_version": "14.8"}, {}
        self.flow._component_inputs, self.flow._bind_build_volumes = lambda: dict(current), mock.Mock()
        self.assertEqual(self.flow._stale_components(), [])
        self.flow._run_patches(["overlay"])
        self.assertEqual(self.flow._stale_components(), ["TC"])
        self.flow._refresh_components(["KC"])                             # 只重建了内核，TrustCache 仍算过期
        self.assertEqual(self.flow._stale_components(), ["TC"])
        self.flow._refresh_components(["TC"])
        self.assertEqual(self.flow._stale_components(), [])
        self.flow._run_patches(["overlay"])                               # 没有改过的补丁：不用重建
        self.assertEqual(self.flow._stale_components(), [])

    def test_build_reuses_components_until_code_changes(self):
        """patch-rootfs 建好的内核，紧接着 build 不用再建一遍；代码变了才重建。"""
        current = {n: "same" for n in self.flow.COMPONENTS}
        for n in current:
            (self.tmp / f"boot_{n}.img4").write_bytes(b"x")
            setattr(self.flow, "_build_" + n.lower(), mock.Mock())
        (self.tmp / "kc.lzss").write_bytes(b"x")
        self.flow.ctx.t, self.flow.ctx.patch_reports = {"name": "x", "mounts": {}, "bootargs": "", "os_version": "14.8"}, {}
        self.flow._component_inputs, self.flow._bind_build_volumes = lambda: dict(current), mock.Mock()
        self.flow._code = "a"
        self.flow._refresh_components(list(current))
        self.assertEqual(self.flow._outdated_components(), [])
        self.flow._code = "b"
        self.assertEqual(self.flow._outdated_components(), list(self.flow.COMPONENTS))
        self.assertEqual(self.flow._stale_components(), [])               # boot 不因代码更新换内核


class CdhashTests(unittest.TestCase):
    def signed(self, digest):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        binary = tmp / "tool"
        shutil.copy("/usr/bin/true", binary)
        subprocess.run(["codesign", "-s", "-", "-f", f"--digest-algorithm={digest}", str(binary)],
                       check=True, capture_output=True)
        return str(binary)

    def test_sha1_only_binary_gets_sha1_entry_type(self):
        # Cydia 底包里有约 150 个只带 sha1 CodeDirectory 的旧工具，TrustCache 条目类型必须是 1。
        # 新版 codesign 不再允许只签 sha1，这里用 Cydia 里 bin/sed 的真实输出。
        stderr = ("Hash type=sha1 size=20\n"
                  "CandidateCDHash sha1=b501e1aba6dca0d414d34d2f1084b2f26e2fe028\n"
                  "CDHash=b501e1aba6dca0d414d34d2f1084b2f26e2fe028\n")
        result = subprocess.CompletedProcess([], 0, stdout="", stderr=stderr)
        with patch("core.trustcache.subprocess.run", return_value=result):
            digest, kind = TrustCache._cdhash_any("sed")
        self.assertEqual(digest.hex(), "b501e1aba6dca0d414d34d2f1084b2f26e2fe028")
        self.assertEqual(kind, TrustCache.HASH_SHA1)

    @unittest.skipUnless(sys.platform == "darwin", "requires Apple codesign -d")
    def test_sha256_preferred_and_matches_cdhash(self):
        path = self.signed("sha1,sha256")
        digest, kind = TrustCache._cdhash_any(path)
        self.assertEqual(kind, TrustCache.HASH_SHA256)
        self.assertEqual(digest, TrustCache._cdhash(path))


if __name__ == "__main__":
    unittest.main()
