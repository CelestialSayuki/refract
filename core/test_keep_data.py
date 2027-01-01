"""保留数据重装：同版本、都是 rootless 才留越狱环境；15 的目录名跟着新 System 的 UUID 改。"""
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from patches.jailbreak.palera1n.ios15.rootfs.rootless_bootstrap import package
from patches.lib.keys import keep_data


class Shell:
    def sh(self, command, data=None, **_):
        return subprocess.run(["/bin/sh", "-c", command], input=data, check=True, capture_output=True).stdout


class KeepJailbreak(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name).resolve()

    def kept(self, was, version, mode):
        (self.data / "jb").mkdir(exist_ok=True)
        ctx = SimpleNamespace(slot={"data": 2, "version": version}, data_mount=str(self.data), ssh=Shell(), installation=mock.Mock(),
                              t={"version": f"ios{version}", "jailbreak_mode": mode, "data_protection": "none"})
        with mock.patch.object(keep_data, "source_version", return_value=was), mock.patch.object(keep_data, "unlock"):
            keep_data.check(ctx, {}, False)
        keep_data.clean(ctx)
        self.assertEqual((self.data / "jb").exists(), ctx.keep_jailbreak)
        return ctx.keep_jailbreak

    def test_only_same_version_rootless(self):
        self.assertTrue(self.kept("16", "16", "rootless"))
        self.assertFalse(self.kept("15", "16", "rootless"))
        self.assertFalse(self.kept("16", "16", "rootful"))

    def test_staged_system_apps_are_replaced_not_mixed(self):
        template, data = self.data / "template", self.data / "data"
        for root, name in ((template, "new"), (data, "old")):
            (root / "staged_system_apps/A.app").mkdir(parents=True)
            (root / "staged_system_apps/A.app" / name).touch()
        (data / "mine").touch()
        ctx = SimpleNamespace(data_mount=str(data), ssh=Shell())
        with mock.patch.object(keep_data, "writable", return_value=True), mock.patch.object(keep_data, "_add") as add:
            keep_data.merge(ctx, template)
        self.assertFalse((data / "staged_system_apps/A.app/old").exists())
        self.assertIn("staged_system_apps/A.app/new", add.call_args.args[1])
        self.assertTrue((data / "mine").exists())

    def test_ios15_follows_the_new_system_uuid(self):
        preboot = self.data / "private/preboot"
        done = preboot / "OLD/jb-refract-19H422/procursus/.refract/configured"
        done.parent.mkdir(parents=True)
        done.touch()
        ctx = SimpleNamespace(data_mount=str(self.data), installation=mock.Mock())
        for _ in range(2):                       # 第二次：已经在新名字下，不动
            package._clear_staging(ctx, Shell(), {"runtime_root": "/private/var/private/preboot/NEW/jb-refract-19H422/procursus"})
            self.assertEqual([p.name for p in preboot.iterdir()], ["NEW"])
            self.assertTrue((preboot / "NEW" / done.relative_to(preboot / "OLD")).exists())


if __name__ == "__main__":
    unittest.main()
