"""无 Apple 文件的离线测试。用小型合成 IPSW、原机表和新版机型表。"""
import hashlib
import json
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from core import prepare, prepare_images, target
from patches.device.s5l8960x.rootfs import prepare_data as model
from patches.shared.rootfs import jetsam

EXPECTED = {"j71-ios17": ("J71b", "iPad7,5", "21H472"), "j71-ios18": ("J171", "iPad7,11", "22H401"),
            "j72-ios17": ("J72b", "iPad7,6", "21H472"), "j72-ios18": ("J172", "iPad7,12", "22H401")}


def put(root, rel, value):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(value if isinstance(value, bytes) else plistlib.dumps(value))
    return path


def make_roots(work, p):
    roots = work / "old", work / "new"
    for root, profile in zip(roots, (p["native"], p["donor"])):
        put(root, model.VERSION, {"ProductVersion": profile["os_version"], "ProductBuildVersion": profile["build"]})
    old, new = roots
    own, base = p["native"]["model"], p["donor"]["model"]
    native = {}
    for path in jetsam.NATIVE_VALUES:
        node = native
        for part in path[:-1]:
            node = node.setdefault(part, {})
        node[path[-1]] = 11
    native["PListDevice"] = {"MemoryCapacity": "1024", "board": own}
    donor = {"PListDevice": {"MemoryCapacity": "3072"}, "System": {"newService": 99},
             "SystemXPCService": {"newDefault": True}}
    put(old, jetsam.PLIST.format(own), {"Version4": native})
    put(new, jetsam.PLIST.format(base.upper()), {"Version4": donor})
    put(old, f"usr/share/firmware/multitouch/{own}.mtprops", own.encode())
    put(old, f"System/Library/Watchdog/ThermalMonitor.bundle/{own}AP.bundle/Info.plist", {"board": own})
    put(new, f"System/Library/ThermalMonitor/{base}AP-Info.plist", {"board": base})
    for folder, names in model.MEDIA.items():
        put(new, f"{folder}/{base}/New.plist", {"board": base})
        for name in names:
            put(new, f"{folder}/{base}/{name}", {"board": base})
            put(old, f"{model.TOOLBOX}/{own}/{name}", {"board": own})
    put(old, "usr/local/standalone/firmware/Baseband/private.dat", b"excluded")
    return roots


def identity(board, os_name="os.dmg", behavior="Erase"):
    paths = {"OS": os_name, "Cryptex1,SystemOS": "system.dmg", "Cryptex1,AppOS": "app.dmg"}
    return {"Info": {"DeviceClass": board + "AP", "RestoreBehavior": behavior},
            "Manifest": {name: {"Info": {"Path": value}} for name, value in paths.items()}}


def ipsw(work, profile, *, identities=None, payload=b"TEST", **fields):
    board = profile["model"]
    manifest = {"ProductVersion": profile["os_version"], "ProductBuildVersion": profile["build"],
                "SupportedProductTypes": [profile["product"]],
                "BuildIdentities": identities or [identity("other"), identity(board, "other.dmg", "Update"),
                                                  identity(board.lower())], **fields}
    path = work / profile["ipsw"]
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("BuildManifest.plist", plistlib.dumps(manifest, fmt=plistlib.FMT_BINARY))
        for name in ("os.dmg", "system.dmg", "app.dmg"):
            archive.writestr(name, payload)
    profile["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    return path


class OfflineAir(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.work = Path(directory.name)
        self.p = prepare.profiles()["j72-ios18"]
        self.out = self.work / "layer.zip"

    def test_four_pairs_are_separate_from_installer(self):
        all_profiles = prepare.profiles()
        self.assertEqual(set(all_profiles), set(EXPECTED))
        for name, profile in all_profiles.items():
            src = profile["donor"]
            self.assertEqual((src["model"], src["product"], src["build"]), EXPECTED[name])
            self.assertEqual(profile["cellular_hardware"], name.startswith("j72-"))
            self.assertEqual(profile["ram_mib"], 1024)
            self.assertFalse(profile["installable"] or profile["bootable"])
            self.assertNotIn(name, target.names())
            with self.assertRaises(KeyError):
                target.load(name)
        for board in ("j71", "j72"):
            self.assertEqual(list(target.versions(board)), ["13", "14", "15", "16"])
            self.assertEqual(target.load(board + "-ios16")["build"], "20H392")

    def test_cli_does_not_need_a_device(self):
        command = [sys.executable, str(Path(target.REPO) / "refract.py"), "prepare"]
        env = {k: v for k, v in os.environ.items() if k != target.DEVICE_ENV}
        result = subprocess.run(command + ["--json"], capture_output=True, cwd=self.work, env=env, check=True)
        self.assertEqual(set(json.loads(result.stdout)), set(EXPECTED))
        for extra in (["--target", "j85-ios18"], ["--target", "j72-ios18", "--allow-experimental"],
                      ["--target", "j72-ios18", "--system", "new:18"], ["--output", "new.zip"]):
            self.assertEqual(subprocess.run(command + extra, cwd=self.work, capture_output=True).returncode, 2)
        self.assertEqual(list(self.work.iterdir()), [])

    def test_each_overlay_keeps_new_services_and_uses_own_data(self):
        for name, profile in prepare.profiles().items():
            with self.subTest(name=name):
                roots = make_roots(self.work / name, profile)
                board = profile["native"]["model"]
                out = self.work / (name + ".zip")
                expected = prepare.run(profile, roots=roots)
                self.assertFalse(out.exists())
                self.assertEqual(expected, prepare.run(profile, roots=roots, output=out))
                self.assertEqual(expected["missing"], [])
                with zipfile.ZipFile(out) as archive:
                    self.assertIsNone(archive.testzip())
                    self.assertEqual(json.loads(archive.read("profile.json")), expected)
                    self.assertFalse(any("Baseband" in f for f in archive.namelist()))
                    table = plistlib.loads(archive.read("overlay/" + jetsam.PLIST.format(board)))["Version4"]
                    self.assertEqual(table["PListDevice"], {"MemoryCapacity": "1024", "board": board})
                    self.assertEqual(table["System"]["newService"], 99)
                    self.assertEqual(table["System"]["Override"]["Global"]["KernelHighWaterMark"], 11)
                    sound = f"overlay/{model.EXPERIENCE}/{board}/SystemSoundMaximumVolume.plist"
                    self.assertEqual(plistlib.loads(archive.read(sound))["board"], board)
                    touch = f"overlay/usr/share/firmware/multitouch/{board}.mtprops"
                    self.assertEqual(archive.read(touch), board.encode())
                    for path, entry in expected["files"].items():
                        self.assertEqual(hashlib.sha256(archive.read("overlay/" + path)).hexdigest(), entry["sha256"])
                second = out.with_suffix(".copy.zip")
                prepare.run(profile, roots=roots, output=second)
                self.assertEqual(out.read_bytes(), second.read_bytes())

    def test_no_overwrite(self):
        self.out.write_bytes(b"original")
        with self.assertRaisesRegex(ValueError, "new"):
            prepare.run(self.p, roots=make_roots(self.work, self.p), output=self.out)
        self.assertEqual(self.out.read_bytes(), b"original")

    def test_missing_optional_never_uses_donor_sound(self):
        roots = make_roots(self.work, self.p)
        key = f"{model.TOOLBOX}/J72/SystemSoundMaximumVolume.plist"
        (roots[0] / key).unlink()
        report = prepare.run(self.p, roots=roots)
        self.assertIn(key, report["missing"])
        self.assertNotIn(f"{model.EXPERIENCE}/J72/SystemSoundMaximumVolume.plist", report["files"])

    def test_fails_closed_on_wrong_root_board_or_memory(self):
        roots = make_roots(self.work, self.p)
        for p in (prepare.profiles()["j71-ios18"], prepare.profiles()["j72-ios17"]):
            with self.assertRaises(ValueError):
                prepare.run(p, roots=roots, output=self.out)
        put(roots[0], jetsam.PLIST.format("J72"), {"Version4": {"PListDevice": {"MemoryCapacity": "3072"}}})
        with self.assertRaisesRegex(ValueError, "jetsam"):
            prepare.run(self.p, roots=roots, output=self.out)
        self.assertFalse(self.out.exists())

    def test_symlink_refused(self):
        roots = make_roots(self.work, self.p)
        path = roots[0] / "usr/share/firmware/multitouch/J72.mtprops"
        path.unlink()
        path.symlink_to(roots[0] / model.VERSION)
        with self.assertRaisesRegex(ValueError, "Symlink"):
            prepare.run(self.p, roots=roots, output=self.out)
        self.assertFalse(self.out.exists())

    def test_manifest_picks_matching_board_and_image_set(self):
        for profile in prepare.profiles().values():
            ipsw(self.work, profile["donor"])
            result = prepare.run(profile, ipsw_dir=self.work)["verified_images"]
            self.assertEqual(set(result), {"donor"})
            self.assertEqual(result["donor"]["os"]["path"], "os.dmg")
            self.assertEqual(result["donor"]["cryptex_app"]["path"], "app.dmg")
            self.assertEqual(result["donor"]["cryptex_os"]["path"], "system.dmg")

    def test_invalid_manifests(self):
        for fields in ({"ProductBuildVersion": "OTHER"}, {"ProductVersion": "18.6"},
                       {"SupportedProductTypes": ["iPad7,11"]}, {"identities": [identity("J171")]},
                       {"identities": [identity("J172", "../outside")]},
                       {"identities": [identity("J172", "missing.dmg")]},
                       {"identities": [identity("J172"), identity("J172", "app.dmg")]}):
            with self.subTest(case=fields):
                ipsw(self.work, self.p["donor"], **fields)
                with self.assertRaises(ValueError):
                    prepare.run(self.p, ipsw_dir=self.work)

    def test_mismatch_before_reading_zip(self):
        ipsw(self.work, self.p["donor"]).write_bytes(b"broken")
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            prepare.run(self.p, ipsw_dir=self.work)

    def test_aea_index_only(self):
        ipsw(self.work, self.p["native"])
        ipsw(self.work, self.p["donor"], payload=b"AEA1")
        self.assertTrue(prepare.run(self.p, ipsw_dir=self.work)["verified_images"]["donor"]["os"]["aea"])
        with patch.object(prepare_images.dmg, "attach") as mount, self.assertRaisesRegex(ValueError, "AEA"):
            prepare.run(self.p, ipsw_dir=self.work, output=self.out)
        mount.assert_not_called()
        self.assertFalse(self.out.exists())

    def test_mounted_folder_order_and_cleanup(self):
        roots = make_roots(self.work, self.p)
        for key in ("native", "donor"):
            ipsw(self.work, self.p[key])
        with patch.object(prepare_images.dmg, "attach", side_effect=roots[::-1]) as mount, \
                patch.object(prepare_images.dmg, "detach") as unmount:
            result = prepare.run(self.p, ipsw_dir=self.work, output=self.out)
        self.assertEqual(len(result["verified_images"]), 2)
        self.assertEqual(mount.call_count, 2)
        self.assertEqual(unmount.call_count, 2)
        self.assertFalse(list(self.work.glob(".refract-*")))
        self.assertTrue(self.out.is_file())

    def test_failure_unmounts_both_and_leaves_no_output(self):
        roots = make_roots(self.work, self.p)
        for key in ("native", "donor"):
            ipsw(self.work, self.p[key])
        (roots[0] / model.VERSION).unlink()
        with patch.object(prepare_images.dmg, "attach", side_effect=roots[::-1]), \
                patch.object(prepare_images.dmg, "detach") as unmount, self.assertRaises(ValueError):
            prepare.run(self.p, ipsw_dir=self.work, output=self.out)
        self.assertEqual(unmount.call_count, 2)
        self.assertFalse(list(self.work.glob(".refract-*")))
        self.assertFalse(self.out.exists())

    def test_command_line_from_roots(self):
        for name, profile in prepare.profiles().items():
            roots = make_roots(self.work / name, profile)
            output = self.work / (name + ".zip")
            command = [sys.executable, str(Path(target.REPO) / "refract.py"), "prepare", "--target", name,
                       "--roots", *roots, "--output", output, "--json"]
            result = subprocess.run(command, cwd=self.work, capture_output=True, check=True)
            with zipfile.ZipFile(output) as archive:
                self.assertEqual(json.loads(result.stdout), json.loads(archive.read("profile.json")))

    def test_unmount_error_keeps_temporary_image_and_skips_publish(self):
        roots = make_roots(self.work, self.p)
        for key in ("native", "donor"):
            ipsw(self.work, self.p[key])
        with patch.object(prepare_images.dmg, "attach", side_effect=roots[::-1]), \
                patch.object(prepare_images.dmg, "detach", side_effect=[RuntimeError("busy"), None]) as detach, \
                self.assertRaisesRegex(RuntimeError, "Temporary files kept"):
            prepare.run(self.p, ipsw_dir=self.work, output=self.out)
        self.assertEqual(detach.call_count, 2)
        self.assertEqual(len(list(self.work.glob(".refract-*/os.dmg"))), 1)
        self.assertFalse(self.out.exists())
