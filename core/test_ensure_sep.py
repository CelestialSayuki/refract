"""ensure_sep：加载后要等 SEP 应答，已加载过一份就不再加载第二份。"""
import contextlib
import unittest
from types import SimpleNamespace
from unittest import mock

from core import log, ramdisk


class EnsureSepTests(unittest.TestCase):
    def device(self, failing_pings, dead=False):
        rd = ramdisk.Ramdisk.__new__(ramdisk.Ramdisk)
        rd.ctx = SimpleNamespace(t={"device": {"id": "n66"}, "slices": {"xart": 3, "preboot": 6}})
        self.calls, pings = [], {"n": 0}

        def sh(command, **kwargs):
            self.calls.append(command)
            if command == "/sbin/mount":
                return b"/dev/disk0s1s3 on /mnt7 (apfs, local)\n"
            if "--ping" in command:
                pings["n"] += 1
                if dead and pings["n"] > failing_pings:
                    return b""            # 连接断了：ssh 没有输出
                return b"ping failed\nrc=1" if pings["n"] <= failing_pings else b"rc=0"
            return b"yes" if command.startswith("test -s") else b""

        rd.sh = sh
        return rd

    def run_ensure(self, rd):
        @contextlib.contextmanager
        def roots(_rd, _index):
            yield ["/mnt5/X"]

        with mock.patch.object(ramdisk, "preboot_roots", roots), mock.patch.object(ramdisk.time, "sleep"):
            rd.ensure_sep()

    def loads(self):
        return [c for c in self.calls if "--load" in c]

    def test_waits_for_sep_after_load(self):
        self.run_ensure(self.device(failing_pings=4))
        self.assertEqual(len(self.loads()), 1)
        self.assertLess(self.calls.index("/usr/libexec/seputil --gigalocker-init"), self.calls.index(self.loads()[0]))

    def test_ipsw_source_skips_preboot_and_loads_once(self):
        rd = self.device(failing_pings=3)
        rd.build_sep_firmware = mock.Mock(return_value="/tmp/sep.img4")
        rd._load_sep_from = mock.Mock()
        with mock.patch.dict(ramdisk.os.environ, {"REFRACT_SEP_SOURCE": "ipsw"}), \
                mock.patch.object(ramdisk, "preboot_roots", side_effect=AssertionError("不应访问 Preboot")), \
                mock.patch.object(ramdisk.time, "sleep"):
            rd.ensure_sep()
        rd._load_sep_from.assert_called_once_with("/tmp/sep.img4")
        self.assertEqual(self.calls.count("/usr/libexec/seputil --gigalocker-init"), 1)
        self.assertEqual(self.loads(), [])

    def test_unknown_sep_source_is_rejected(self):
        import contextlib
        import io
        rd = self.device(failing_pings=1)
        with mock.patch.dict(ramdisk.os.environ, {"REFRACT_SEP_SOURCE": "x"}), \
                contextlib.redirect_stderr(io.StringIO()), self.assertRaises(log.Die):
            rd.ensure_sep()

    def test_dead_connection_is_not_a_ping_answer(self):
        import contextlib
        import io
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(log.Die):
            self.run_ensure(self.device(failing_pings=1, dead=True))
        self.assertEqual(len(self.loads()), 1)

    def test_no_second_load_when_sep_never_answers(self):
        with mock.patch.object(log, "die", side_effect=log.Die) if hasattr(log, "Die") else mock.patch.object(log, "die", side_effect=SystemExit):
            with self.assertRaises((log.Die if hasattr(log, "Die") else SystemExit)):
                self.run_ensure(self.device(failing_pings=10**6))
        self.assertEqual(len(self.loads()), 1)


if __name__ == "__main__":
    unittest.main()
