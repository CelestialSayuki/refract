"""Host-only regression tests for N61 (iPhone 6) iOS 16.7.16 support."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("REFRACT_DEVICE", "n61")

from core import donors, flow, target
from core.context import Context, REPO
from core.native_device import DEVICES, native_device
from patches.n61 import donor_whitelist
from patches.n56.ios16.impl.kc import touch_personality, wlan_4345
from patches.n56.ios16.impl.rootfs import avgestalt, bluetoothd, motion
from patches.n56.shared.impl.kc.j96 import wifi as wifi15
from patches.n56.shared.impl.rootfs import baseband_firmware
from patches.n56.shared.impl.rootfs.thermal_import import build as thermal_build, embed as thermal_embed


REPO_PATH = Path(REPO)
NATIVE_KERNEL = REPO_PATH / "ipsw/cache/derived/ios15-19H422/n56/kernel.raw"
FIRMWARE_DIR = REPO_PATH / "ipsw/cache/derived/ios15-19H422/n56/firmware"


def _local_donor_dir():
    env_path = os.environ.get("N61_DONOR")
    if env_path:
        return Path(env_path)
    donors_root = REPO_PATH / "state/n61/donors"
    if donors_root.is_dir():
        candidates = sorted(p for p in donors_root.iterdir() if p.is_dir())
        if candidates:
            return candidates[0]
    return donors_root / "missing"


DONOR_DIR = _local_donor_dir()


class N61PortTests(unittest.TestCase):
    def test_target_and_port_configs(self):
        t = target.load("n61-ios16")
        self.assertEqual(t["device"]["id"], "n61")
        self.assertEqual(t["device"]["model"], "n61ap")
        self.assertEqual(t["device"]["product"], "iPhone7,2")
        self.assertEqual(t["device"]["touch"], "multi-touch,n61")
        self.assertEqual(t["native"]["logo"], "Firmware/all_flash/applelogo@2x~iphone.im4p")
        self.assertEqual(t["build"], "20H392")
        self.assertEqual(t["root_device"], "disk1s")
        from ports import n61_ios16
        self.assertEqual(n61_ios16.PORT["workdir"], "build/n61-ios16-20H392/current")

    def test_n61_donor_whitelist_verified(self):
        self.assertTrue(donor_whitelist.covers("usr/share/firmware/multitouch/N61.mtprops"))
        self.assertTrue(donor_whitelist.covers("System/Library/Watchdog/ThermalMonitor.bundle/ThermalMonitor"))
        if DONOR_DIR.is_dir():
            self.assertEqual(donors.verify(str(DONOR_DIR), entries=donor_whitelist.union()), [])

    def test_native_device_selection(self):
        ctx = Context("n61-ios16", dry_run=True)
        dev = native_device(ctx)
        self.assertEqual(dev.model, "N61")
        self.assertEqual(dev.firmware, "tempranillo")
        self.assertEqual(dev.thermal_product, 0x43a35)

    def test_bluetoothd_n61_product_type(self):
        patches = bluetoothd.patches_for("N61")
        n61 = DEVICES["N61"].product_type
        self.assertEqual(patches[0][2], n61[:16])
        self.assertEqual(patches[2][2], n61[:16])
        self.assertEqual(len(patches[1][2]), 8)
        self.assertEqual(len(patches[3][2]), 8)

    def test_avgestalt_supports_both_n56_and_n61(self):
        _, old, new, _ = avgestalt.EDITS[0]
        self.assertEqual(len(old), len(new))
        self.assertEqual(new, b"N56-N61-J71t-J72t\0\0\0")
        models = new.rstrip(b"\0").decode().split("-")
        self.assertIn("N56", models)
        self.assertIn("N61", models)

    def test_motion_patches_both_n56_and_n61_slots(self):
        self.assertEqual(len(motion.LOCATIOND_EDITS[2][1]), 8)
        self.assertEqual(len(motion.LOCATIOND_EDITS[2][2]), 8)
        self.assertEqual(len(motion.EDITS[2][1]), 8)
        self.assertEqual(len(motion.EDITS[6][1]), 8)

    def test_touch_personality_n61(self):
        if not NATIVE_KERNEL.is_file():
            self.skipTest("native kernel.raw absent")
        entry = touch_personality.native_n61_personality(NATIVE_KERNEL)
        self.assertEqual(entry["IONameMatch"], ["multi-touch,n61"])
        self.assertEqual(entry["mt-merge-personality"], "C1F59,1")

    def test_wlan_4345_n61_tempranillo(self):
        if not FIRMWARE_DIR.is_dir():
            self.skipTest("native B1 firmware dir absent")
        files = wifi15.native_files(FIRMWARE_DIR, wifi15.N61_APPROVED)
        self.assertEqual(set(files), set(wifi15.N61_APPROVED))

    def test_baseband_donor_firmware_root(self):
        if not DONOR_DIR.is_dir():
            self.skipTest("N61 donor snapshot absent")
        with tempfile.TemporaryDirectory() as tmp:
            root = baseband_firmware.build_donor_firmware_root(DONOR_DIR, Path(tmp) / "bb")
            for rel in baseband_firmware.FIRMWARE_PATHS:
                self.assertTrue((root / rel / "bbticket.der").is_file())
                self.assertTrue((root / rel / "sbl1.mbn").is_file())

    def test_thermal_n61_embed_and_validate(self):
        thermal_native = DONOR_DIR / "System/Library/Watchdog/ThermalMonitor.bundle/ThermalMonitor"
        os_dmg = REPO_PATH / "ipsw/cache/derived/ios16-20H392/087-86694-044.dmg"
        if not (thermal_native.is_file() and os_dmg.is_file()):
            self.skipTest("thermal native or cached D21 OS dmg absent")
        from core import dmg as dmgs
        from patches.n56.ios16.impl.rootfs.common import CACHE, os_root
        os_mnt = CACHE / "mnt/os"
        was_mounted = os.path.ismount(os_mnt)
        try:
            source = (os_root() / "usr/libexec/thermalmonitord").read_bytes()
            native = thermal_native.read_bytes()
            out, model = thermal_embed.embed(source, native, model="N61")
            report = thermal_build.validate(source, out, model)
            self.assertEqual(model["model"], "N61")
            self.assertEqual(model["class_name"], DEVICES["N61"].thermal_class)
            self.assertEqual(report["classes_after"], report["classes_before"] + 1)
            self.assertEqual(report["original_text_changes"], "factory entry B only")
        finally:
            if not was_mounted and os.path.ismount(os_mnt):
                dmgs.detach(str(os_mnt))

    def test_build_logo_sshrd_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctx = Context("n61-ios16", workdir=tmp, dry_run=False)
            extracted = []

            class DummyTools:
                def img4_extract(self, src, dst):
                    extracted.append((src, dst))
                    Path(dst).write_bytes(b"raw-logo")

                def img4_sign(self, src, dst, tag):
                    Path(dst).write_bytes(b"signed-" + tag.encode())

            ctx.tools = DummyTools()
            out = Path(tmp) / "boot_logo.img4"
            with mock.patch.object(flow.os.path, "isfile", side_effect=lambda p: p.endswith("logo.img4")):
                flow.build_logo(ctx, str(out))
            self.assertEqual(out.read_bytes(), b"signed-logo")
            self.assertEqual(len(extracted), 1)

    def test_dry_run_new16_does_not_mutate_volumes(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_file = Path(tmp) / "volumes.json"
            initial = {
                "device_id": "0000000000000001",
                "identified": {
                    "1": {"index": 1, "name": "System", "role": 0, "encrypted": False,
                          "kind": "System", "version": "12", "build": "16H88", "marker": None, "probed": True, "note": ""},
                    "2": {"index": 2, "name": "Data", "role": 0, "encrypted": True,
                          "kind": "Data", "version": None, "build": None, "marker": None, "probed": False, "note": ""},
                    "3": {"index": 3, "name": "Baseband Data", "role": 0, "encrypted": False,
                          "kind": "Baseband", "version": None, "build": None, "marker": None, "probed": False, "note": ""},
                },
                "systems": {},
                "content": {"1": "12 Sys", "2": "12 Data", "3": "baseband"},
            }
            state_file.write_text(json.dumps(initial, indent=2) + "\n")
            before = state_file.read_bytes()
            env = dict(os.environ, REFRACT_DEVICE="n61", REFRACT_SLOTS_STATE=str(state_file))
            res = subprocess.run(
                [sys.executable, str(REPO_PATH / "refract.py"), "all", "--device", "n61", "--system", "new:16", "--dry-run"],
                cwd=str(REPO_PATH), env=env, capture_output=True, text=True, check=False)
            output = res.stdout + res.stderr
            self.assertEqual(res.returncode, 0, msg=output)
            self.assertEqual(state_file.read_bytes(), before)
            self.assertIn("build/systems/16-1", output)
            self.assertIn("[>] boot", output)
            slots_res = subprocess.run(
                [sys.executable, str(REPO_PATH / "refract.py"), "--device", "n61", "slots", "list", "--json"],
                cwd=str(REPO_PATH), env=env, capture_output=True, text=True, check=True)
            payload = json.loads(slots_res.stdout)
            self.assertEqual(payload["device_id"], "0000000000000001")
            self.assertNotIn("16-1", payload["systems"])


if __name__ == "__main__":
    unittest.main()
