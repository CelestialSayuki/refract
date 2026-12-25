"""阻止睡眠：只在有 caffeinate 的 Mac 上起一个，跟着本进程结束，起不来不影响操作。"""
import os
import shutil
import subprocess
import sys
import time
import unittest
from unittest import mock

from core import keep_awake


class KeepAwakeTests(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.object(keep_awake, "_proc", None)
        patch.start()
        self.addCleanup(patch.stop)

    def test_follows_this_process_and_starts_once(self):
        with mock.patch.object(sys, "platform", "darwin"), \
                mock.patch.object(keep_awake.shutil, "which", return_value="/usr/bin/caffeinate"), \
                mock.patch.object(keep_awake.subprocess, "Popen") as popen:
            popen.return_value.poll.return_value = None
            keep_awake.start()
            keep_awake.start()
        popen.assert_called_once()
        argv = popen.call_args.args[0]
        self.assertEqual(argv[0], "/usr/bin/caffeinate")
        self.assertEqual(argv[-2:], ["-w", str(os.getpid())])

    def test_other_hosts_skip(self):
        with mock.patch.object(sys, "platform", "linux"), \
                mock.patch.object(keep_awake.subprocess, "Popen") as popen, \
                mock.patch.object(keep_awake.log, "warn") as warn:
            keep_awake.start()
        popen.assert_not_called()
        warn.assert_not_called()

    def test_missing_tool_only_warns(self):
        with mock.patch.object(sys, "platform", "darwin"), \
                mock.patch.object(keep_awake.subprocess, "Popen", side_effect=FileNotFoundError("caffeinate")), \
                mock.patch.object(keep_awake.log, "warn") as warn:
            keep_awake.start()
        warn.assert_called_once()

    @unittest.skipUnless(sys.platform == "darwin" and shutil.which("caffeinate"), "需要 macOS 的 caffeinate")
    def test_nothing_left_after_exit_error_interrupt_or_kill(self):
        repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        for ending in ("pass", "raise SystemExit(1)", "os.kill(os.getpid(), signal.SIGINT); time.sleep(5)",
                       "os.kill(os.getpid(), signal.SIGKILL)"):
            with self.subTest(ending):
                code = ("import os, signal, time\nfrom core import keep_awake\nkeep_awake.start()\n"
                        "time.sleep(0.5)\nprint(keep_awake._proc.pid, keep_awake._proc.poll(), flush=True)\n"
                        f"{ending}\n")
                out = subprocess.run([sys.executable, "-c", code], cwd=repo, capture_output=True, timeout=30)
                pid, early = out.stdout.split()
                self.assertEqual(early, b"None", "caffeinate 提前退出了")
                pid = int(pid)
                for _ in range(50):
                    try:
                        os.kill(pid, 0)
                    except ProcessLookupError:
                        break
                    time.sleep(0.1)
                else:
                    self.fail("caffeinate 还在运行")


if __name__ == "__main__":
    unittest.main()
