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

    def test_web_pages_may_outgrow_the_mac_limit(self):
        web = {"com.apple.WebKit.WebContent": 1000, "com.apple.WebKit.GPU": 200}
        base = {"Version4": {**self.BASE["Version4"], "XPCService": {"Override": {
            label: {"ActiveSoftMemoryLimit": mb, "InactiveSoftMemoryLimit": mb, "JetsamPriority": 1} for label, mb in web.items()}}}}
        table, *_ = jetsam.compose(base)
        for (_, label), mb in jetsam.WEB.items():
            self.assertEqual(table["Version4"]["XPCService"]["Override"][label],
                             {"ActiveSoftMemoryLimit": mb, "InactiveSoftMemoryLimit": mb, "JetsamPriority": 1})
        small, *_ = jetsam.compose(base, relaxed_mb=768)            # 1 GB 内存的机型：照底表
        for label, mb in web.items():
            self.assertEqual(small["Version4"]["XPCService"]["Override"][label]["ActiveSoftMemoryLimit"], mb)

    def test_compose_is_idempotent(self):
        table, *_ = jetsam.compose(self.BASE)
        again, changes, limits, _ = jetsam.compose(table)
        self.assertEqual((again, changes, limits), (table, [], []))


if __name__ == "__main__":
    unittest.main()
