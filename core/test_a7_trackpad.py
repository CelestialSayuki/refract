"""Check that the J86 Magic Trackpad 2 patch only replaces the Bluetooth personality."""
import plistlib
import unittest
from types import SimpleNamespace

from core import patch, target
from patches.device.s5l8960x.macos12.kc import trackpad_bt as bt
from patches.device.s5l8960x.macos12.rootfs import ipados
from patches.lib.epitaxy.emit import encode_entry


def profile():
    return {
        "CFBundleIdentifier": bt.BUNDLE, "IOClass": "AppleMultitouchTrackpadHIDEventDriver",
        "IOProviderClass": "IOHIDInterface", "VendorID": 76, "ProductIDArray": [613],
        "DeviceUsagePairs": [{"DeviceUsagePage": 1, "DeviceUsage": 2}],
        "DefaultMultitouchProperties": {
            "parser-type": 1000, "parser-options": 39, "SupportsGestureScrolling": True,
            "IOCFPlugInTypes": {"plugin": bt.PLUGIN}, "HIDAccelCurves": [{"gain": 123}],
        },
    }


class A7TrackpadTests(unittest.TestCase):
    def test_j86_pairs_kernel_and_daemon(self):
        for model in ("j85", "j86", "j81"):
            with self.subTest(model=model):
                ctx = SimpleNamespace(t=target.load(model + "-macos12"))
                steps = {p.id for p in patch.select(ctx.t)["kc"]}
                self.assertEqual("kc.trackpad_bt" in steps, model == "j86")
                self.assertEqual("kc.trackpad_personality" in steps, model == "j81")
                if model != "j81":
                    self.assertEqual(ipados._trackpad_bt(ctx), model == "j86")

    def test_on_demand_keeps_the_existing_service_and_usb_match(self):
        job = ipados.TRACKPAD_ON_DEMAND
        for key in ("Label", "ProgramArguments"):
            self.assertEqual(job[key], ipados.TRACKPAD_PLIST_DATA[key])
        self.assertNotIn("RunAtLoad", job)
        self.assertNotIn("KeepAlive", job)
        events = job["LaunchEvents"]["com.apple.iokit.matching"]
        self.assertEqual(events["MagicTrackpad2"], {
            "IOProviderClass": "AppleMultitouchDevice", "IOMatchLaunchStream": True,
            "IOPropertyMatch": {"Transport": "Bluetooth", "VendorID": 76, "ProductID": 613},
        })
        self.assertEqual(events["TouchPad"], {
            "IOProviderClass": "IOHIDDevice", "IOMatchLaunchStream": True,
            "DeviceUsagePage": 0x0d, "DeviceUsage": 5,
        })

    def test_only_bt_changes(self):
        usb = bt.IOS.replace("(BT)", "(USB)")
        before = {usb: {"VendorID": 1452}, bt.IOS: {"old": {"children": [{}, {}]}}, "Keyboard": {"key": True}}
        source = profile()
        xml = bt._replace(encode_entry(before, compact=True), source)
        actual = plistlib.loads(xml, fmt=plistlib.FMT_XML)
        self.assertEqual(actual[usb], before[usb])
        self.assertEqual(actual["Keyboard"], before["Keyboard"])
        props = actual[bt.IOS]["DefaultMultitouchProperties"]
        self.assertEqual(props, bt.SENSOR | source["DefaultMultitouchProperties"])
        self.assertEqual(props["Sensor Surface Descriptor"][:8], bytes.fromhex("f03c0000202b0000"))
        self.assertIn(b'<key>Family ID</key><integer size="32">0x81</integer>', xml)
        self.assertIn(b'<key>parser-type</key><integer size="64">0x3e8</integer>', xml)

    def test_reject_ambiguous_or_incompatible_profiles(self):
        key = f"<key>{bt.IOS}</key>".encode()
        entry = key + b"<dict><string>old</string></dict>"
        for xml in (b"", entry * 2, entry[:-7], entry.replace(b"<string>", b'<string ID="5">')):
            with self.assertRaises(ValueError):
                bt._replace(xml, profile())
        wrong = profile()
        wrong["ProductIDArray"].append(615)
        kernel = SimpleNamespace(kexts={bt.BUNDLE: {"IOKitPersonalities": {bt.IOS: wrong}}})
        with self.assertRaises(ValueError):
            bt._profile(kernel, bt.IOS)
        wrong["DefaultMultitouchProperties"]["parser-type"] = 1001
        with self.assertRaises(ValueError):
            bt._replace(entry, wrong)
