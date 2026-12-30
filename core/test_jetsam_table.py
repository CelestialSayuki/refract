"""jetsam 表（rootfs.jetsam）：重启后拿不回状态的守护进程不能留在最低档。"""
import unittest

from patches.system.macos12.rootfs import jetsam

STATEFUL = ("com.apple.coreservices.launchservicesd", "com.apple.pboard", "com.apple.notifyd",
            "com.apple.distnoted.xpc.agent", "com.apple.lsd", "com.apple.UserEventAgent-Aqua")


class JetsamTable(unittest.TestCase):
    BASE = {"Version4": {"Daemon": {"Override": {
        "Global": {"JetsamPriority": 0}, "com.apple.notifyd": {"JetsamPriority": 2, "ActiveSoftMemoryLimit": 25}}}}}

    def test_stateful_daemons_outlive_apps(self):
        table, *_ = jetsam.compose(self.BASE)
        override = table["Version4"]["Daemon"]["Override"]
        for label in STATEFUL:
            self.assertEqual(override[label]["JetsamPriority"], jetsam.SYSTEM)
        self.assertEqual(override["com.apple.notifyd"]["ActiveSoftMemoryLimit"], 25)

    def test_compose_is_idempotent(self):
        table, *_ = jetsam.compose(self.BASE)
        again, changes, limits, _ = jetsam.compose(table)
        self.assertEqual((again, changes, limits), (table, [], []))


if __name__ == "__main__":
    unittest.main()
