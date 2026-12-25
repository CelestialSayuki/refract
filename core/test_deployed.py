"""已部署 cdhash 的记录：代码变了、设备上还是旧文件时，旧 cdhash 仍要进 TrustCache。"""
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("REFRACT_DEVICE", "j81")

from core import log
from patches.system.macos12.impl.rootfs import deployed
from patches.system.macos12.rootfs.macos_data import MacosData

OLD, NEW = "aa" * 20, "bb" * 20
LAYER = "rootfs.macos_userland"


class DeployedTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.ctx = SimpleNamespace(wk=lambda name: str(self.work / name))

    def mark(self, patch_id=LAYER):
        (self.work / ".checkpoints").mkdir(exist_ok=True)
        (self.work / ".checkpoints" / patch_id).write_text("")

    def test_old_files_stay_trusted(self):
        deployed.record(self.ctx, LAYER, [(OLD, "2")])
        with mock.patch.object(log, "warn") as warn:
            self.assertEqual([tuple(r) for r in deployed.merge(self.ctx, [(NEW, 2)])], [(OLD, 2)])
        self.assertIn(LAYER, warn.call_args[0][0])

    def test_nothing_extra_when_up_to_date(self):
        deployed.record(self.ctx, LAYER, [(OLD, 2)])
        deployed.record(self.ctx, LAYER, [(NEW, 2)])               # 重装：覆盖旧记录
        with mock.patch.object(log, "warn") as warn:
            self.assertEqual(deployed.merge(self.ctx, [(NEW, 2)]), [])
        warn.assert_not_called()

    def test_adopt_system_installed_before_records_existed(self):
        rows = mock.Mock(return_value=[(OLD, 2)])
        deployed.adopt(self.ctx, LAYER, rows)                      # 没部署过：不认
        rows.assert_not_called()
        self.mark()
        deployed.adopt(self.ctx, LAYER, rows)
        deployed.adopt(self.ctx, LAYER, lambda: [(NEW, 2)])        # 已有记录：之后重做的清单不能盖掉它
        self.assertEqual([tuple(r) for r in deployed.merge(self.ctx, [(NEW, 2)])], [(OLD, 2)])


class FinalizeTests(unittest.TestCase):
    """rootfs-finalize：firmlink 设过的系统在清断点之前停下。"""
    def check(self, installed):
        def sh(cmd, **_):
            if cmd.startswith("cat "):
                return b"/Library\tLibrary\n"
            return b"set\n" if installed else b"unset\n"
        MacosData().check_finalize(SimpleNamespace(ssh=SimpleNamespace(sh=sh)))

    def test_installed_stops(self):
        with self.assertRaises(log.Die):
            self.check(True)

    def test_unfinished_install_goes_on(self):
        self.check(False)


if __name__ == "__main__":
    unittest.main()
