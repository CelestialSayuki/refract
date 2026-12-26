"""N66 离线回归测试。PMU 测试只读取已有缓存，解包结果留在临时目录。"""
from copy import deepcopy
from contextlib import redirect_stderr
import hashlib
import importlib
import io
import json
from pathlib import Path
import plistlib
import runpy
import shlex
import shutil
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch as mock_patch

from core import log, patch, target
from devices.n66 import DEVICE
from patches.device.n66.ios16.impl.rootfs import actuator, agx, backboardd, baseband, camera, resources, telephony
from patches.device.s8000.ios16.hooks import before_system_write
from patches.device.s8000.impl.dt.dt_patch import parse, repack
from patches.device.s8000.impl.dt.n66_platform import chosen_defaults, configure_pcie
from patches.device.s8000.ios16.dt.pcie import Pcie, Wifi
from patches.device.s8000.ios16.dt.platform import Platform
from patches.device.s8000.ios16.dt.boot_volumes import BootVolumes
from patches.device.s8000.ios16.dt.xnu22 import Xnu22
from patches.device.s8000.ios16.impl import trustcache
from patches.device.s8000.ios16.impl.rootfs import cryptexes as cry
from patches.device.s8000.impl.dt.boot_volumes import align_root_name, bind_fstab, expected_paths
from patches.device.s8000.ios16.rootfs.base_stream import BaseStream
from patches.device.s8000.ios16.rootfs.finish import Finish
from patches.device.s8000.impl.rootfs.jetsam import JETSAM, WEB_CONTENT_LIMITS, compose_jetsam
from patches.device.t7000.ios16.impl.kc import boot_volumes
from patches.lib.devicetree import add_prop, find_node_by_path, remove_prop


def node(name, **attrs):
    items = []
    for key, value in {"name": name, **attrs}.items():
        if isinstance(value, str):
            add_prop(items, key, value, len(value) + 1, 3)
        else:
            add_prop(items, key, value)
    return items


def fixture():
    root = node("device-tree", model="iPhone8,2", compatible="N66AP")
    bus = node("arm-io", compatible="arm-io,s8000")
    ctrl = node("apcie", compatible="apcie,s8000")
    root.append(bus)
    bus.append(ctrl)
    complex_node = node("usb-complex")
    complex_node.append(node("usb-device", compatible="usb-device,s8000",
                             **{"configuration-string": "stdMuxPTPEthValIDA", "num-of-eps": 14,
                                "eps-dir-bitmap": 612, "fifo-depth": 2080, "product-id": 4776}))
    bus.append(complex_node)
    for port, endpoint in enumerate(("s3e", "wlan", "baseband-pcie")):
        bridge = node(f"pci-bridge{port}", **{"apcie-port": port})
        if not port:
            add_prop(bridge, "nvme-mode", "", 0, 0)
        extra = {"compatible": "wlan-pcie,bcm4350"} if endpoint == "wlan" else {}
        bridge.append(node(endpoint, device_type="pcie-device", **extra))
        ctrl.append(bridge)
    root.append(node("unrelated", compatible="keep-me"))
    return root


def bridge(tree, index):
    return find_node_by_path(tree, ["arm-io", "apcie", f"pci-bridge{index}"])


class ChosenTests(unittest.TestCase):
    def test_default_plan_preserves_native_usb(self):
        from core.context import Context, REPO
        from core.host import tool_issue
        from core.tools import Tools

        with TemporaryDirectory() as folder:
            ctx = Context(config(), workdir=folder)
            if (tool_issue(str(Path(REPO, ctx.t["tools"]["img4"]))) or
                    not Path(ctx.derived_root, ctx.t["derived"]["n66_dt"]).is_file()):
                self.skipTest("缺少 img4 或 N66 原机设备树")
            ctx.tools = Tools(ctx)
            base, *steps = patch.select(ctx.t)["dt"]
            raw = base.apply(ctx)
            path = ["arm-io", "usb-complex", "usb-device"]
            original = find_node_by_path(parse(Path(raw).read_bytes())["device-tree"], path)
            self.assertTrue(original)
            for step in steps:
                raw = step.apply(ctx, raw)
            result = parse(Path(raw).read_bytes())["device-tree"]
            self.assertEqual(find_node_by_path(result, path), original)

    def test_platform_and_xnu22_roundtrip(self):
        tree = fixture()
        chosen = node("chosen", **{"nvram-bank-count": 0, "nvram-bank-size": 0, "nvram-current-bank": 0})
        add_prop(chosen, "nvram-proxy-data", "keep", 8192, 3)
        tree.append(chosen)
        fstab = node("fstab")
        for name, role in (("System", 1), ("Data", 64), ("Preboot", 16)):
            fstab.append(node(name.lower() + "-vol", **{"vol.fs_name": name, "vol.fs_role": role}))
        add_prop(fstab[-1], "vol.fs_spec", "/dev/disk0s1s6", 15, 3)
        tree.append(node("filesystems") + [fstab])
        before = repack({"device-tree": tree})
        with TemporaryDirectory() as folder:
            ctx = SimpleNamespace(t=config(), wk=Path(folder).joinpath, patch_reports={})
            source = ctx.wk("native.dt")
            source.write_bytes(before)
            platform = Platform().apply(ctx, source)
            volumes = BootVolumes().apply(ctx, platform)
            self.assertEqual(ctx.patch_reports["dt.boot_volumes"],
                             {"System": "/dev/disk0s1s8", "Data": "/dev/disk0s1s9"})
            result = Path(Xnu22().apply(ctx, volumes)).read_bytes()
            self.assertEqual(source.read_bytes(), before)
            self.assertEqual(ctx.patch_reports["dt.xnu22"],
                             {"nvram-bank-count": 1, "volumes": ["/dev/disk1s8", "/dev/disk1s9"]})
            self.assertEqual(json.loads(ctx.wk("DeviceTree.jsonc").read_bytes()), parse(result))
        doc = parse(result)
        root = doc["device-tree"]
        bind_fstab(root, expected_paths(ctx.t), verify=True)
        for name in ("system-vol", "data-vol"):
            remove_prop(find_node_by_path(root, ["filesystems", "fstab", name]), "vol.fs_spec")
        self.assertEqual(chosen_defaults(root, DEVICE["memory"], xnu22=True), {})
        expected = {"dram-base": (0x800000000, 8), "dram-size": (0x80000000, 8),
                    "nvram-total-size": (8192, 4), "nvram-bank-size": (8192, 4),
                    "nvram-bank-count": (1, 4), "nvram-current-bank": (0, 4)}
        ch = find_node_by_path(root, ["chosen"])
        self.assertEqual({p["name"]: (p["value"], p["length"]) for p in ch if p["name"] in expected}, expected)
        for key in ("dram-base", "dram-size", "nvram-total-size"):
            remove_prop(ch, key)
        for key in ("nvram-bank-count", "nvram-bank-size"):
            add_prop(ch, key, 0)
        self.assertEqual(repack(doc), before)

    def test_reject_conflicts_before_writing(self):
        for key, value, width in (("nvram-bank-size", 16384, 4), ("nvram-current-bank", 1, 4),
                                  ("dram-size", 0, 4), ("dram-size", 0x40000000, 8)):
            chosen = node("chosen")
            add_prop(chosen, "nvram-proxy-data", "", 8192, 3)
            add_prop(chosen, key, value, width)
            before = deepcopy(chosen)
            with self.subTest(key=key, width=width), self.assertRaisesRegex(ValueError, key):
                chosen_defaults([chosen], DEVICE["memory"], xnu22=True)
            self.assertEqual(chosen, before)


class PcieBridgesTests(unittest.TestCase):
    def test_display_phandle_and_selector(self):
        from patches.device.s8000.impl.kc.matching import check_links
        tree = node("device-tree")
        tree.append(node("disp0", **{"AAPL,phandle": 0x5C}))
        source = node("backlight")
        tree.append(source)
        key = "function-disp_aap_ctrl"
        add_prop(source, key, r"\\x00\x00\x00aPDA", 8, 5)
        actual = parse(repack({"device-tree": tree}))["device-tree"]
        check_links(actual, [("backlight", key, "disp0", b"ADPa")])
        with self.assertRaisesRegex(ValueError, "ADPi"):
            check_links(actual, [("backlight", key, "disp0", b"ADPi")])

    def test_roundtrip_only_adds_bridge_matches_and_wlan_flags(self):
        original = repack({"device-tree": fixture()})
        with TemporaryDirectory() as folder:
            ctx = SimpleNamespace(t={"device": DEVICE}, patch_reports={}, wk=Path(folder).joinpath)
            source = ctx.wk("input.dt")
            source.write_bytes(original)
            bridges = Path(Pcie().apply(ctx, source))
            self.assertNotIn(b"built-in", bridges.read_bytes())
            result = Path(Wifi().apply(ctx, bridges)).read_bytes()
            self.assertEqual(source.read_bytes(), original)
            self.assertEqual(len(ctx.patch_reports["dt.n66_pcie"]["added"]), 3)
            self.assertEqual(len(ctx.patch_reports["dt.n66_wifi"]["added"]), 2)
        doc = parse(result)
        tree = doc["device-tree"]
        self.assertEqual(configure_pcie(tree), [])
        for i in range(3):
            b = bridge(tree, i)
            self.assertEqual([p["value"] for p in b if isinstance(p, dict)
                              and p["name"] == "compatible"], ["apcie-bridge"])
            remove_prop(b, "compatible")
        for b in (bridge(tree, 1), find_node_by_path(bridge(tree, 1), ["wlan"])):
            self.assertEqual([(p["length"], p["value"]) for p in b
                              if isinstance(p, dict) and p["name"] == "built-in"], [(0, "")])
            remove_prop(b, "built-in")
        self.assertEqual(repack(doc), original)

    def test_reject_wrong_wlan_before_changing_other_bridges(self):
        for field, value in (("compatible", "wlan-pcie,bcm4355"), ("built-in", 1)):
            tree = fixture()
            add_prop(find_node_by_path(bridge(tree, 1), ["wlan"]), field, value)
            before = deepcopy(tree)
            with self.subTest(field=field), self.assertRaises(ValueError):
                configure_pcie(tree)
            self.assertEqual(tree, before)

    def test_reject_conflicting_tag(self):
        tree = fixture()
        add_prop(bridge(tree, 0), "compatible", "other", 6, 3)
        before = deepcopy(tree)
        with self.assertRaisesRegex(ValueError, "compatible"):
            configure_pcie(tree)
        self.assertEqual(tree, before)

    def test_reject_wrong_topology(self):
        for key in ("apcie-port", "nvme-mode"):
            tree = fixture()
            remove_prop(bridge(tree, 0), key)
            with self.subTest(key=key), self.assertRaises(ValueError):
                configure_pcie(tree)
        tree = fixture()
        bridge(tree, 0).pop()
        with self.assertRaisesRegex(ValueError, "s3e"):
            configure_pcie(tree)


def entry(name, role, **extra):
    fields = {"name": name.lower() + "-vol", "vol.fs_name": name, "vol.fs_role": role, **extra}
    return [{"name": key, "value": value} for key, value in fields.items()]


def config(system=8, data=9):
    t = target.load("n66-ios16")
    t.update(root_part=system, bootargs=f"rd=disk1s{system} -v keepsyms=1 debug=0x100")
    t["mounts"].update(system_b=system, data_b=data)
    return t


def image(t, name):
    return (b"\0rd=md0\0" + t["bootargs"].encode() +
            b'\0root-matching\0<dict ID="0"><key>IOProviderClass</key>'
            b'<string ID="1">IOService</string><key>BSD Name</key><string ID="2">' +
            name + b"</string></dict>\0trailer disk0s1s8")


class SelectionTests(unittest.TestCase):
    def test_n66_keeps_native_ibss(self):
        t = config()
        for features in (["core"], t["features"], [f for f in t["features"] if f != "baseband"]):
            with self.subTest(features=features):
                plan = patch.select({**t, "features": features})
                self.assertFalse(plan.get("ibss"))
                self.assertIn("dt.n66_pcie", {step.id for step in plan["dt"]})

    def test_separate_wireless_features(self):
        from patches.device.s8000.ios16.hooks import before_patch_selection
        for wifi in (False, True):
            for bluetooth in (False, True):
                t = config()
                t["features"] = ["core"] + (["wifi"] if wifi else []) + (["bluetooth"] if bluetooth else [])
                before_patch_selection(SimpleNamespace(t=t))
                plan = patch.select(t)
                ids = {p.id for layer in plan.values() for p in layer}
                self.assertEqual("wlan.dk=0" in t["bootargs"].split(), wifi)
                self.assertIn("dt.n66_pcie", ids)
                self.assertIn("rootfs.n66_resources", ids)
                for step in ("dt.n66_wifi", "kc.n66_wlan", "rootfs.n66_wifi"):
                    self.assertEqual(step in ids, wifi)
                self.assertEqual("rootfs.n66_bluetooth" in ids, bluetooth)
        self.assertTrue({"wifi", "bluetooth"} <= set(config()["features"]))

    def test_wlan_mode_and_kernel_stay_together(self):
        from patches.device.s8000.ios16.hooks import before_patch_selection
        for flag, excluded, active in (("", False, True), ("wlan.dk=0", False, True),
                                       ("wlan.dk=1", False, False), ("", True, False)):
            t = config()
            if flag:
                t["bootargs"] += " " + flag
            if excluded:
                t["exclude"] = [*t["exclude"], "kc.n66_wlan"]
            saved = t["bootargs"]
            ctx = SimpleNamespace(t=t)
            before_patch_selection(ctx)
            before_patch_selection(ctx)
            self.assertEqual(t["bootargs"], saved + (" wlan.dk=0" if not flag and active else ""))
            self.assertEqual("kc.n66_wlan" in [p.id for p in patch.select(t)["kc"]], active)
        t = dict(config(), kc_patches=["kc.pmu"])
        before_patch_selection(SimpleNamespace(t=t))
        self.assertNotIn("wlan.dk", t["bootargs"])
        t["bootargs"] += " wlan.dk=1 wlan.dk=0"
        with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
            before_patch_selection(SimpleNamespace(t=t))

    def test_selection(self):
        t = config()
        selected = patch.select(t)
        self.assertEqual(t["patch_groups"], ["shared", "device/s8000", "device/n66",
                                             "device/s8000/ios16", "device/n66/ios16"])
        inputs = importlib.import_module(t["input_builder"])
        generated = {t["derived"][k] for picks in inputs.COMPONENTS.values() for k in picks.values()}
        self.assertEqual(generated, set(inputs.OUTPUTS))
        self.assertEqual([p.id for p in selected["dt"]],
                         ["dt.base", "dt.platform", "dt.n66_pcie", "dt.n66_wifi", "dt.boot_volumes", "dt.xnu22"])
        self.assertEqual([p.id for p in selected["kc"]],
                         ["kc.j71s_clean", "kc.boot_volumes", "kc.pmu", "kc.n66_tristar", "kc.hsic_match",
                          "kc.layout", "kc.display", "kc.charging", "kc.touch", "kc.n66_sep_credential", "kc.panic_log",
                          "kc.n66_system_volume", "kc.n66_baseband", "kc.n66_audio", "kc.n66_vibration",
                          "kc.n66_wlan"])
        self.assertEqual([p.id for p in selected["rootfs"]],
                         ["rootfs.base_stream", "rootfs.model_files", "rootfs.jetsam",
                          "rootfs.n66_resources", "rootfs.n66_telephony", "rootfs.n66_agx",
                          "rootfs.n66_backboardd", "rootfs.n66_baseband", "rootfs.n66_camera",
                          "rootfs.n66_radio", "rootfs.n66_actuator",
                          "rootfs.n66_wifi", "rootfs.n66_bluetooth",
                          "rootfs.n66_kernelcache", "rootfs.finish"])
        n56 = [p.id for p in patch.select(target.load("n56-ios16"))["rootfs"]]
        self.assertIn("rootfs.kernelcache", n56)
        self.assertNotIn("rootfs.n66_kernelcache", n56)
        self.assertNotIn("rootfs.n66_telephony", n56)
        self.assertNotIn(agx.PATCH_ID, n56)
        self.assertNotIn(camera.PATCH_ID, n56)
        without = patch.select(dict(t, features=[f for f in t["features"] if f != "camera"]))
        self.assertNotIn(camera.PATCH_ID, {p.id for p in without["rootfs"]})
        self.assertEqual([p.id for p in selected["kc"]], [p.id for p in without["kc"]])
        self.assertNotIn(backboardd.PATCH_ID, n56)
        self.assertIn("rootfs.backboardd", n56)
        self.assertFalse(target.load("n56-ios16").get("bind_root_name"))

    def test_kc_space_follows_resolved_selection(self):
        from patches.device.s8000.ios16.impl.kc.drivers import bundles
        panel = {"AppleChestnutDisplayPMU", "ApplePinotLCD"}
        for features, expected in (("core", set()), ("core pmu", set()), ("core display", panel),
                                   ("core touch", panel), ("core charging", {"AppleSN2400Charger"})):
            with self.subTest(features=features):
                plans = patch.select({**config(), "features": features.split()})
                ids = [p.id for p in plans["kc"]]
                self.assertEqual(agx.PATCH_ID in [p.id for p in plans["rootfs"]], "display" in features.split())
                self.assertEqual(backboardd.PATCH_ID in [p.id for p in plans["rootfs"]], "kc.touch" in ids)
                self.assertEqual(ids[-1], "kc.n66_system_volume")
                self.assertNotIn("kc.n66_wlan", ids)
                self.assertNotIn("kc.palera1n", ids)
                self.assertEqual(bundles(plans["kc"]), expected)
                self.assertEqual("kc.pmu" in ids, features != "core")
                self.assertEqual("kc.n66_tristar" in ids, features != "core")
                self.assertEqual("kc.layout" in ids, bool(expected))
                if expected:
                    self.assertLess(ids.index("kc.pmu"), ids.index("kc.layout"))
                    first = "kc.display" if "kc.display" in ids else "kc.charging"
                    self.assertLess(ids.index("kc.layout"), ids.index(first))
                if "kc.touch" in ids:
                    self.assertLess(ids.index("kc.display"), ids.index("kc.touch"))
        reduced = patch.select({**config(), "features": ["core", "pmu"], "kc_patches": ["kc.pmu"]})
        self.assertEqual([p.id for p in reduced["kc"]], ["kc.j71s_clean", "kc.boot_volumes", "kc.pmu"])
        self.assertEqual(reduced["kc"][2].donor, "n66")
        self.assertEqual(bundles(reduced["kc"]), set())

    def test_model_by_board(self):
        from patches.device.s8000.impl.model import hw
        ctx = SimpleNamespace(t=config())
        self.assertEqual((*hw(ctx).DRIVERS, "AppleD2255PMU"), ctx.t["kc_report_keys"])
        self.assertIn(("i2c0/pmu", "pmu,d2255", "AppleD2365PMU", "AppleARMIICDevice"),
                      hw(ctx).MATCHES)
        ctx.t["device"] = {**ctx.t["device"], "model": "n66map"}
        with self.assertRaises(ValueError):
            hw(ctx)


class TransplantScanTests(unittest.TestCase):
    def test_piece_slots_preserve_boundaries_and_duplicates(self):
        from patches.device.t7000.ios16.impl.kc.transplant.apply import _piece_slots
        slots = [0, 4, 8, 8, 12, 16, 24, 28, 32, 36]
        pieces = [dict(old=28, size=8), dict(old=4, size=12), dict(old=8, size=4)]
        self.assertEqual(_piece_slots(slots, pieces), [4, 8, 8, 12, 28, 32])
        self.assertEqual(_piece_slots(slots, []), [])

    def test_zero_runs_align_after_claims_and_keep_exact_fits(self):
        from patches.device.t7000.ios16.impl.kc.transplant.apply import _zero_runs
        raw = bytes(31) + b"x" + bytes(48)
        claims = [(0x1020, 0x1028, "reserved")]
        runs = list(_zero_runs(raw, 0x1001, claims, 16, 16))
        self.assertEqual(runs, [(0x1010, 16), (0x1030, 33)])
        self.assertEqual(list(_zero_runs(raw, 0x1001, claims, 34, 16)), [])


class AudioSelectionTests(unittest.TestCase):
    def test_sound_features_do_not_pull_in_each_other_or_cellular(self):
        from patches.device.n66.ios16.impl.kc import audio
        for flags in ([], ["audio"], ["vibration"], ["audio", "vibration"]):
            for cellular in (False, True):
                with self.subTest(flags=flags, cellular=cellular):
                    t = config()
                    t["features"] = [f for f in t["features"] if f not in ("audio", "vibration", "baseband")]
                    t["features"] += flags + (["baseband"] if cellular else [])
                    plan = patch.select(t)
                    ids = [p.id for p in plan["kc"]]
                    self.assertEqual(actuator.PATCH_ID in {p.id for p in plan["rootfs"]}, "vibration" in flags)
                    self.assertEqual("kc.n66_baseband" in ids, cellular)
                    for name in ("audio", "vibration"):
                        step = "kc.n66_" + name
                        self.assertEqual(step in ids, name in flags)
                        if name in flags:
                            self.assertLess(ids.index(step), ids.index("kc.n66_wlan"))
                            if cellular:
                                self.assertLess(ids.index("kc.n66_baseband"), ids.index(step))
                    if flags:
                        speaker, motor = "audio" in flags, "vibration" in flags
                        amp = audio.personalities(audio.AMP, speaker, motor)
                        if speaker and motor:
                            self.assertIsNone(amp)
                        else:
                            self.assertEqual(amp["AppleCS35L19Audio"]["IONameMatch"],
                                             ["audio-speaker" if speaker else "audio-actuator"])
                        self.assertEqual(audio.personalities(audio.CODEC, speaker, motor) is None, speaker)


class RamdiskImageTests(unittest.TestCase):
    def setUp(self):
        from core import ramdisk

        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.cache = root / "state/n66/sshramdisk"
        self.output = root / "tools/SSHRD_Script/sshramdisk"
        self.output.mkdir(parents=True)
        (self.output / "existing").write_bytes(b"keep")
        self.script = self.output.parent / "sshrd.sh"
        self.script.write_text('"$oscheck"/gtar -x --no-overwrite-dir -f sshtars/ssh.tar.gz -C /tmp/SSHRD/\n')
        self.rd = ramdisk.Ramdisk.__new__(ramdisk.Ramdisk)
        self.rd.ctx = SimpleNamespace(t=dict(config(), ramdisk_dir=str(self.cache)))
        self.rd._local_ipsw = Mock(return_value=None)
        self.stamp = ramdisk.QUIET_DROPBEAR_STAMP
        for p in (mock_patch.object(ramdisk, "__file__", str(root / "core/ramdisk.py")),
                  mock_patch.object(ramdisk, "ramdisk_quiet", return_value=True)):
            p.start()
            self.addCleanup(p.stop)

    def images(self, folder, wrapped):
        folder.mkdir(parents=True)
        for name in ("iBSS", "iBEC", "ramdisk", "devicetree", "trustcache", "kernelcache"):
            (folder / (name + ".img4")).write_bytes(b"image")
        if wrapped:
            (folder / self.stamp).write_text("usr/local/bin/dropbear.refract")

    def test_rebuild_wrapped_once(self):
        self.images(self.cache, True)

        def generate(command, cwd):
            self.assertEqual(Path(command[1]).read_text(), self.script.read_text())
            self.images(self.output, False)
            return SimpleNamespace(returncode=0)

        with mock_patch("core.ramdisk.subprocess.run", side_effect=generate) as run:
            self.rd.ensure_images()
            self.rd.ensure_images()
            run.assert_called_once()
        self.assertFalse((self.cache / self.stamp).exists())
        self.assertEqual(len(list(self.cache.parent.glob("pre-native-dropbear-*/sshramdisk/" + self.stamp))), 1)
        self.assertEqual((self.output / "existing").read_bytes(), b"keep")

    def test_reject_bad_rebuild_and_preserve_both_caches(self):
        self.images(self.cache, True)
        for code in (1, 0):
            def generate(command, cwd):
                self.images(self.output, True)
                return SimpleNamespace(returncode=code)

            with self.subTest(code=code), mock_patch("core.ramdisk.subprocess.run", side_effect=generate), \
                    self.assertRaises(log.Die):
                self.rd.ensure_images()
            self.assertTrue((self.cache / self.stamp).exists())
            self.assertEqual((self.output / "existing").read_bytes(), b"keep")

    def test_other_device_can_reuse_quiet_image(self):
        self.images(self.cache, True)
        self.rd.ctx.t["device"] = {"id": "n56"}
        with mock_patch("core.ramdisk.subprocess.run") as run:
            self.rd.ensure_images()
            run.assert_not_called()


class EarlyBootTests(unittest.TestCase):
    def test_panic_before_root_and_native_reboot(self):
        monitor = runpy.run_path(str(Path(__file__).resolve().parents[1] / "tools/capture_serial.py"))["EarlyBoot"]
        args = b"Boot args: -v rd=disk1s8\r\n"
        panic = b"panic(cpu 0 caller 0x123): test\n"
        native = b"Darwin Kernel Version 21.6.0\nBSD root: disk0s1s1\n"
        complete = b"Early boot complete. Continuing system boot.\n"
        for data, status in (
            (args + panic + native + complete, 1),
            (panic + args, 1),
            (args + native + panic, 2),
            (args + b"BSD root: disk1s80\n" + panic, 2),
            (panic + b"Darwin Kernel Version 22.6.0\n" + args, 2),
            (args + b"Still waiting for root device\n" + complete, 2),
            (args + b"BSD root: disk1s8\nboot task failure: mount-phase-2\n", 1),
            (args + b"FATAL KEYBAG ERROR: test\n" + native + complete, 1),
            (args + b"MKB_INIT: Can't load the keybag. tears in rain... Time to die\n", 1),
            (args + b"MKB_INIT: Loading System KeyBag\n", 2),
            (args + b"REBOOTING INTO RECOVERY MODE.\n", 1),
            (args + native + b"REBOOTING INTO RECOVERY MODE.\n", 2),
            (args + b"auto-boot=false\n", 2),
            (b"BSD root: /dev/disk1s8, major 1, minor 8\n" + complete, 0),
        ):
            with self.subTest(data=data), redirect_stderr(io.StringIO()):
                state = monitor("disk1s8")
                for start in range(0, len(data), 7):
                    state.feed(data[start:start + 7])
                self.assertEqual(state.status, status)


class PmuTests(unittest.TestCase):
    def test_tristar_checks_entire_adc_binding(self):
        from patches.device.n66.ios16.kc.tristar import check_channel
        tree = node("device-tree")
        tree.append(node("arm-io") + [node("i2c0") + [
            node("pmu", compatible="pmu,d2255", **{"AAPL,phandle": 77})]])
        charger = node("charger")
        tree.append(charger)
        for handle, selector, channel, gain in [(77, b"Icda", 23, 65536), (78, b"Icda", 23, 65536),
                                                (77, b"Vcda", 23, 65536), (77, b"Icda", 25, 65536),
                                                (77, b"Icda", 23, 1)]:
            raw = struct.pack("<I4sII", handle, selector, channel, gain)
            add_prop(charger, "function-tristar_current", "".join(f"\\x{b:02x}" for b in raw), 16, 0)
            decoded = parse(repack({"device-tree": tree}))["device-tree"]
            if raw == bytes.fromhex("4d000000496364611700000000000100"):
                check_channel(decoded)
            else:
                with self.subTest(raw=raw), self.assertRaises(ValueError):
                    check_channel(decoded)

    def test_native_tables_and_in_place_mapping(self):
        from core.context import Context, REPO
        from core.host import tool_issue
        from core.tools import Tools
        from patches.device.s8000.ios16.impl.kc import hsic_match, layout, pmu
        from patches.lib.kext_layout import prelink_text_chain
        from patches.lib.kernel import Kernel

        with TemporaryDirectory() as folder:
            ctx = Context(config(), workdir=folder)
            if tool_issue(str(Path(REPO, ctx.t["tools"]["img4"]))):
                self.skipTest("没有本机可用的 img4")

            def cached(model):
                path = Path(ctx.derived_root, ctx.t["derived"][model + "_kernel"])
                if not path.is_file():
                    self.skipTest(f"本地没有 {model} 内核缓存")
                raw = Path(folder, model + ".raw")
                Tools(ctx).img4_extract(path, raw)
                return Kernel(raw)

            host, source = cached("j71s"), cached("n66")
            from patches.device.n66.ios16.impl.kc import wlan
            stock = Path(folder, "j71s.raw")
            radio, checks = wlan.install(Path(folder, "n66.raw"), stock, Path(folder))
            wlan.verify(stock, radio)
            self.assertEqual(checks["chain_headers"], len(prelink_text_chain(host)[0]) + 1)
            self.assertEqual(checks["slots_added"], 3140)
            with self.assertRaises(ValueError):
                wlan.verify(stock, stock)
            from patches.device.n66.ios16.impl.kc import panic_log
            # 只改两个版本号，偏移、长度和其余指令均保留 20H392 原值。
            expected = bytearray(host.data)
            for offset, reg in ((0x1B84D4, 10), (0x7FCB04, 9)):
                self.assertEqual(struct.unpack_from("<I", expected, offset)[0], 0x52800080 | reg)
                struct.pack_into("<I", expected, offset, 0x52800040 | reg)
            self.assertTrue(panic_log.adapt(host, source) == expected)
            with self.assertRaises(ValueError):
                panic_log.adapt(host, host)
            del expected
            data, _ = pmu.adapt(host, source)
            out = Path(folder, "pmu.raw")
            out.write_bytes(data)
            result = Kernel(out)
            pmu.verify(host, result, mapped=True, standalone=True)
            self.assertEqual(host.slide_slots(), result.slide_slots())
            self.assertEqual(set(host.kexts), set(result.kexts))
            self.assertEqual(pmu.adapt(result, source)[0], data)
            (_, _, text), (offset, _, table) = pmu._sections(result, pmu.PMU)
            (_, _, original), (_, _, reference) = pmu._sections(source, "com.apple.driver.AppleD2255PMU")
            self.assertEqual(table[0x72:0x72 + 29 * 12], reference[0x2AE:0x2AE + 29 * 12])
            self.assertEqual(table[0x54:0x54 + 25], reference[0x294:0x294 + 25])
            self.assertEqual(text[0x407C:0x40A8], original[0x4A88:0x4AB4])
            self.assertEqual(text[0x6B8:0x6BC], original[0x11DC:0x11E0])

            fixed, report = pmu.tristar_current(result, source)
            self.assertEqual(report, {"channel": 23, "before": 370, "after": 64})
            expected = bytearray(data)
            expected[offset + 0x44C:offset + 0x450] = reference[0x1C0:0x1C4]
            self.assertEqual(fixed, expected)
            calibrated = Path(folder, "tristar.raw")
            calibrated.write_bytes(fixed)
            pmu.verify(host, Kernel(calibrated), mapped=True, tristar=True, standalone=True)
            with self.assertRaises(ValueError):
                pmu.verify(host, result, mapped=True, tristar=True)
            with self.assertRaises(ValueError):
                pmu.tristar_current(host, source)

            ctx.driver_work = Path(folder)
            ctx.patch_reports = {}
            gated = Kernel(hsic_match.apply(ctx, out, "kc.hsic_match"))
            tree = node("device-tree") + [node("baseband", **{"function-pcie_port_control": 1})]
            hsic_match.verify(host, gated, tree)
            pmu.verify(host, gated, mapped=True)
            self.assertEqual(gated.slide_slots(), result.slide_slots())
            seg = next(s for s in result.segs if s["name"] == "__PRELINK_INFO")
            self.assertTrue(gated.data[:seg["fo"]] == result.data[:seg["fo"]])
            self.assertEqual(gated.data[seg["fo"] + seg["fs"]:], result.data[seg["fo"] + seg["fs"]:])
            add_prop(tree[-1], "function-hsic_ready", 1)
            with self.assertRaisesRegex(ValueError, "PCIe"):
                hsic_match.verify(host, gated, tree)

            packed = Kernel(layout.apply(ctx, gated.path, "kc.layout"))
            self.assertEqual(gated.info, packed.info)
            self.assertEqual(gated.segs, packed.segs)
            self.assertEqual(prelink_text_chain(host), prelink_text_chain(packed))
            self.assertTrue(gated.data[:seg["fo"]] == packed.data[:seg["fo"]])
            self.assertGreater(ctx.patch_reports["kc.layout"]["saved"], 0)

            data[offset + 0x72] ^= 1
            out.write_bytes(data)
            with self.assertRaisesRegex(ValueError, "部分修改"):
                pmu.adapt(Kernel(out), source)


class SystemVolumeTests(unittest.TestCase):
    def test_only_verified_change_is_imported(self):
        from patches.device.n66.ios16.impl.kc.system_volume import adapt
        from patches.device.s8000.ios16.impl.kc.drivers import HASHES

        entry = {"offset": "0x4", "stock_instruction": "0x04030201",
                 "patched_instruction": "0x08070605"}
        report = {"stock_sha256": HASHES["j71s"], "status": "offline-validated",
                  "stock_ssv_required": True, "rootvp_authentication_evidence": [entry]}
        current = b"keep\x01\x02\x03\x04data"
        reference = b"skip\x05\x06\x07\x08more"
        result = adapt(current, reference, report)
        self.assertEqual(result, b"keep\x05\x06\x07\x08data")
        for changes in ({"stock_sha256": HASHES["n66"]}, {"status": "failed"},
                        {"stock_ssv_required": False}, {"rootvp_authentication_evidence": []},
                        {"rootvp_authentication_evidence": [entry, entry]},
                        {"rootvp_authentication_evidence": [dict(entry, offset="0x5")]}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                adapt(current, reference, {**report, **changes})
        for src, ref in ((result, reference), (current, current), (current, reference[:-1])):
            with self.assertRaises(ValueError):
                adapt(src, ref, report)


class BootHistoryTests(unittest.TestCase):
    def test_panic_kernel_may_differ_from_collecting_system(self):
        from patches.device.n66.ios16.boot_history import panic_line
        text = ("panic(cpu 0): rootvp not authenticated after mounting\n"
                "Boot args: rd=disk1s8 -v\nKernel version: Darwin Kernel Version 22.6.0")
        report = {"kernel": "Darwin Kernel Version 21.6.0", "panicString": text}
        raw = json.dumps(report)
        self.assertEqual(panic_line(raw, "disk1s8")[0], "disk1s8")
        self.assertIsNone(panic_line(raw, "md0"))
        report["panicString"] += "\nDarwin Kernel Version 21.6.0"
        self.assertIsNone(panic_line(json.dumps(report), "disk1s8"))

    def test_ramdisk_panic_filter_diagnostics(self):
        from patches.device.n66.ios16.boot_history import native_panic
        from unittest.mock import patch as mock_patch
        with TemporaryDirectory() as folder, mock_patch(
                "subprocess.check_output", side_effect=[b"device", b"26", b""] * 3):
            with redirect_stderr(io.StringIO()) as output:
                native_panic(folder, "1a", "md0")
            self.assertIn("没有复制到 panic 文件", output.getvalue())
            Path(folder, "panic-unknown.ips").write_text("private")
            Path(folder, "panic-full-2026-12-20-170000.ips").write_text("{")
            Path(folder, "panic-base-2026-12-20-170100.ips").write_text("{}")
            path = Path(folder, "panic-full-2026-12-20-170200.000.ips.synced")
            body = {"kernel": "Darwin Kernel Version 21.6.0",
                    "panicString": "private\nBoot args: rd=disk0s1s1"}
            path.write_text(json.dumps(body))
            with redirect_stderr(io.StringIO()) as output:
                native_panic(folder, "1a", "md0")
            summary = output.getvalue()
            for expected in ("收到 4 个", "其中 3 个", "JSON 不完整", "缺少 panicString",
                             "170200.000.ips.synced", "根卷不匹配"):
                self.assertIn(expected, summary)
            self.assertNotIn("private", summary)
            body["panicString"] = "panic(cpu 0): test\nBoot args: rd=md0\0"
            path.write_text("\ufeff  " + json.dumps(body))
            with redirect_stderr(io.StringIO()) as output:
                native_panic(folder, "1a", "md0")
            self.assertIn("md0  panic(cpu 0): test", output.getvalue())

    def test_ramdisk_panic_is_distinct_from_native_and_target(self):
        from patches.device.n66.ios16.boot_history import native_panic, panic_line
        from unittest.mock import patch as mock_patch
        raw = '{"os_version":"iPhone OS 15.8.8 (19H422)"}\n' + json.dumps({
            "kernel": "Darwin Kernel Version 21.6.0",
            "panicString": "panic(cpu 0): test\nBoot args: rd=md0 -v\nprivate"})
        self.assertEqual(panic_line(raw, "md0"), ("md0", "panic(cpu 0): test"))
        self.assertIsNone(panic_line(raw, "disk1s8"))
        for other in ("disk0s1s1", "md01", "md0 rd=disk1s8"):
            self.assertIsNone(panic_line(raw.replace("md0", other), "md0"))
        self.assertIsNone(panic_line(raw.replace("21.6", "22.6"), "md0"))
        with TemporaryDirectory() as folder, redirect_stderr(io.StringIO()) as output:
            Path(folder, "panic-full-2026-12-20-170200.ips").write_text(raw)
            Path(folder, "panic-base-2026-12-20-170300.ips").write_text(raw.replace("rd=md0", ""))
            with mock_patch("subprocess.check_output", side_effect=[b"device", b"26", b""]):
                native_panic(folder, "1a", "md0")
        self.assertIn("无法区分原机与 ramdisk", output.getvalue())
        self.assertIn("170200.ips  md0  panic(cpu 0): test", output.getvalue())
        self.assertNotIn("private", output.getvalue())

    def test_root_auth_panic_and_system_seal_flag(self):
        from patches.device.n66.ios16.boot_history import native_panic, inspect_pair
        from unittest.mock import patch as mock_patch
        reason = "panic(cpu 0 caller 0x1): rootvp not authenticated after mounting @bsd_init.c:953"
        with TemporaryDirectory() as folder, mock_patch("subprocess.check_output",
                                                       side_effect=[b"device", b"26", b""] * 4):
            path = Path(folder, "panic-full-2026-12-18-211012.000.ips")
            for args in ("", "Boot args: rd=disk1s8"):
                path.write_text(json.dumps({"kernel": "Darwin Kernel Version 22.6.0",
                                            "panicString": reason + "\n" + args}))
                with redirect_stderr(io.StringIO()) as output:
                    native_panic(folder, "1a", "disk1s8")
                self.assertEqual("根卷已挂载" in output.getvalue(), bool(args))
            path.write_text('{"timestamp":"2026-12-18 21:10:12.00 +0800"}\n' + path.read_text())
            from datetime import datetime
            stamp = datetime.fromisoformat("2026-12-18T13:10:12+00:00").timestamp()
            for delta in (-60, 60):
                with redirect_stderr(io.StringIO()) as output:
                    native_panic(folder, "1a", "disk1s8", kc_mtime=stamp + delta)
                self.assertEqual("报告时间早于" in output.getvalue(), delta > 0)
                self.assertEqual("根卷已挂载" in output.getvalue(), delta < 0)
        system = bytearray(self.block(8, "System16-1"))
        struct.pack_into("<Q", system, 0x38, 0x20)
        struct.pack_into("<Q", system, 0xD8, 3)
        self.apfs.volumes.return_value[0] = (8, 20, self.apfs.with_checksum(system))
        with redirect_stderr(io.StringIO()) as output:
            inspect_pair(self.ctx, self.apfs)
        self.assertIn("封印标志=1 快照数=3", output.getvalue())
        self.assertEqual(output.getvalue().count("封印标志"), 1)
        self.assertIn("APFS 快照数=0", output.getvalue().split("Data s9")[1])

    def test_panic_collected_by_native_system(self):
        from patches.device.n66.ios16.boot_history import native_panic, panic_line
        from unittest.mock import patch as mock_patch
        header = '{"os_version":"iPhone OS 15.8.8 (19H422)"}\n'
        body = {"panicString": "panic(cpu 0): test\nBoot args: rd=disk1s8 -v\nprivate",
                "kernel": "Darwin Kernel Version 22.6.0"}
        raw = header + json.dumps(body)
        self.assertIsNone(panic_line(raw, "disk1s80"))
        self.assertIsNone(panic_line(raw.replace("22.6", "21.6"), "disk1s8"))
        self.assertIsNone(panic_line(raw[:-1], "disk1s8"))
        self.assertIn("未记录根卷", panic_line(raw.replace("rd=disk1s8", ""), "disk1s8")[0])
        with TemporaryDirectory() as folder, redirect_stderr(io.StringIO()) as output:
            Path(folder, "panic-full-2026-12-18-204600.ips").write_text(raw)
            Path(folder, "panic-base-2026-12-18-204700.ips").write_text(raw.replace("disk1s8", "disk1s9"))
            with mock_patch("subprocess.check_output", side_effect=[b"device", b"26", b""]) as run:
                native_panic(folder, "000000000000001a", "disk1s8")
                self.assertEqual(run.call_args.args[0], ("idevicecrashreport", "-u", "device",
                                                         "--keep", "--filter", "panic-", folder))
            with mock_patch("subprocess.check_output", side_effect=[b"device", b"27"]) as run:
                with self.assertRaises(log.Die):
                    native_panic(folder, "000000000000001a", "disk1s8")
                self.assertEqual(run.call_count, 2)
        self.assertIn("204600.ips  disk1s8  panic(cpu 0): test", output.getvalue())
        self.assertNotIn("private", output.getvalue())

    def setUp(self):
        from core.apfs import Apfs
        self.ctx = SimpleNamespace(slot={"system": 8, "data": 9,
                                         "names": {"system": "System16-1", "data": "Data16-1"}},
                                   t={"slices": DEVICE["slices"]}, wk=Mock())
        self.apfs = Apfs(self.ctx)
        self.apfs.volumes = Mock(return_value=[(8, 20, self.block(8, "System16-1")),
                                               (9, 30, self.block(9, "Data16-1"))])

    def block(self, index, name):
        sb = bytearray(4096)
        struct.pack_into("<4sI", sb, 32, b"APSB", index - 1)
        struct.pack_into("<256s", sb, 0x2c0, name.encode())
        struct.pack_into("<32sQQ", sb, 0x110, b"apfs_kext (123.456)", 10**9, 1)
        struct.pack_into("<32sQQ", sb, 0x140, b"apfs_kext (1934.141.2)", 3*10**9, 3)
        struct.pack_into("<32sQQ", sb, 0x170, b"private\ntext", 2*10**9, 2)
        if index == 9:
            struct.pack_into("<32sQQ", sb, 0x290, b"apfs_kext (2142.140.9.704.1)", 10**9, 1)
        return self.apfs.with_checksum(sb)

    def test_reports_only_kernel_history_without_accessing_ssh(self):
        from patches.device.n66.ios16.boot_history import inspect_pair
        with redirect_stderr(io.StringIO()) as output:
            inspect_pair(self.ctx, self.apfs)
        text = output.getvalue()
        self.assertNotIn("123.456", text)
        self.assertNotIn("private", text)
        self.assertEqual(text.count("1934.141.2"), 2)
        self.assertIn("APFS 2142.140.9.704.1  1970-01-01T00:00:01+00:00  xid=1", text)
        self.assertLess(text.index("Data s9"), text.index("APFS 2142"))

    def test_native_check_validates_roles_and_uses_readonly_s2_metadata(self):
        from core.apfs import ROLE_OFF
        from patches.device.n66.ios16.boot_history import check_native

        def volume(index, role):
            sb = bytearray(self.block(index, "native"))
            struct.pack_into("<H", sb, ROLE_OFF, role)
            return index, 0, self.apfs.with_checksum(sb)

        vols = [volume(i, role) for i, role in ((1, 1), (2, 0x40), (3, 0x100), (6, 0x10))]
        with redirect_stderr(io.StringIO()) as output:
            for invalid in (vols[:-1], [*vols, volume(9, 0x40)], [volume(1, 0), *vols[1:]]):
                rd = Mock()
                self.apfs.volumes.return_value = invalid
                with self.assertRaises(log.Die):
                    check_native(rd, self.apfs)
                rd.sh.assert_not_called()
            self.apfs.volumes.return_value = vols
            rd._sep_ping.return_value = "ping failed"
            check_native(rd, self.apfs)
            rd.sh.assert_not_called()
            rd.require_sep.assert_not_called()
            rd._sep_ping.return_value = "ok"
            base = b"/dev/md0 on / (hfs, local)\n"
            mount = b"/dev/disk0s1s2 on /mnt3 (apfs, local, read-only, protect)\n"
            rd.sh.side_effect = [base, b"", base + mount, b"", b"present", *([b""] * 6)]
            check_native(rd, self.apfs)
            commands = [call.args[0] for call in rd.sh.call_args_list]
            self.assertEqual(commands[1], "/sbin/mount_apfs -o ro,protect /dev/disk0s1s2 /mnt3")
            self.assertEqual(commands[-1], "/sbin/umount /mnt3")
            self.assertIn("非空普通文件", output.getvalue())
            self.assertNotRegex(" ".join(commands), r"\b(cat|dd|rm|mkdir|chmod|chown|create_systembag)\b")
            rd.sh.reset_mock()
            rd.sh.side_effect = [base + mount, b"", b"present", *([b""] * 5)]
            check_native(rd, self.apfs)
            self.assertFalse(any("umount" in c.args[0] or "mount_apfs" in c.args[0]
                                 for c in rd.sh.call_args_list))
            for bad in (mount.replace(b", protect", b""), mount.replace(b"read-only, ", b""),
                        mount + mount, mount + b"devfs on /mnt3/dev (devfs, local)"):
                rd.sh.side_effect = [base + bad]
                with self.assertRaises(log.Die):
                    check_native(rd, self.apfs)

    def test_systembag_checks_metadata_only_on_own_readonly_mount(self):
        from patches.device.n66.ios16.boot_history import check_data
        with TemporaryDirectory() as folder, redirect_stderr(io.StringIO()) as output:
            root = Path(folder)
            shell = LocalShell(root)
            data = root / "mnt3"
            marker = data / ".refract-slot"
            bag = data / "keybags/systembag.kb"
            put(marker, b"16-1\n")
            mounted = b"/dev/disk0s1s9 on /mnt3 (apfs, local, read-only)\n"

            def run(command, **kwargs):
                if command == "/sbin/mount":
                    return b"/dev/md0 on / (hfs, local)\n" + shell.mounts
                if command == "/sbin/mount_apfs -o ro /dev/disk0s1s9 /mnt3":
                    shell.mounts = mounted
                elif command == "/sbin/umount /mnt3":
                    shell.mounts = b""
                else:
                    return shell.sh(command, **kwargs)

            rd = Mock()
            rd.sh.side_effect = run
            pending = bag.with_suffix(".kb.writing")
            for case in ("nodir", "nofile", "empty", "link", "pending", "pending-link", "wrong-slot"):
                if case == "nofile":
                    bag.parent.mkdir()
                elif case == "empty":
                    bag.touch()
                elif case == "link":
                    bag.unlink()
                    bag.symlink_to(marker)
                elif case == "pending":
                    bag.unlink()
                    bag.write_bytes(b"private-content")
                    pending.touch()
                elif case == "pending-link":
                    pending.unlink()
                    pending.symlink_to("missing")
                elif case == "wrong-slot":
                    pending.unlink()
                    marker.write_bytes(b"16-2")
                with self.subTest(case=case), self.assertRaises(log.Die):
                    check_data(rd, 9, "16-1")
                self.assertEqual(shell.mounts, b"")
            marker.write_bytes(b"16-1")
            check_data(rd, 9, "16-1")
            self.assertIn("非空普通文件", output.getvalue())
            self.assertNotIn("private-content", output.getvalue())
            self.assertEqual(shell.mounts, b"")
            shell.mounts = mounted
            rd.sh.reset_mock()
            with self.assertRaises(log.Die):
                check_data(rd, 9, "16-1")
            rd.sh.assert_called_once_with("/sbin/mount")

    def test_ramdisk_boot_checks_bound_volume_before_any_reboot(self):
        from unittest.mock import patch as mock_patch
        from core.flow import Flow
        from patches.device.s8000.ios16.hooks import before_ramdisk_boot

        ctx = self.ctx
        ctx.t["device"] = DEVICE
        ctx.slot.update(id="16-1", version="16")
        state = {"device_id": "aa", "systems": {"16-1": dict(ctx.slot)}}
        flow = Flow.__new__(Flow)
        flow.ctx, flow.rd = ctx, Mock()
        ctx.tool = Mock(return_value="irecovery")
        ctx.hook = lambda name, rd: before_ramdisk_boot(ctx, rd) if name == "before_ramdisk_boot" else None
        flow.rd.ready.return_value = True
        with mock_patch("core.flow.run", return_value=SimpleNamespace(stdout=b"")), \
                mock_patch("core.slots.load_state", return_value=state), \
                mock_patch("core.apfs.Apfs", return_value=self.apfs), \
                mock_patch("core.llb.Llb") as llb, redirect_stderr(io.StringIO()):
            flow.rd.read_ecid_ramdisk.return_value = "bb"
            with self.assertRaises(log.Die):
                flow._reboot_if_auto_dfu()
            self.apfs.volumes.assert_not_called()
            flow.rd.read_ecid_ramdisk.return_value = "aa"
            state["systems"]["16-1"]["data"] = 10
            with self.assertRaises(log.Die):
                flow._reboot_if_auto_dfu()
            flow.rd.sh.assert_not_called()
            state["systems"]["16-1"]["data"] = 9
            responses = [b"/dev/md0 on / (hfs, local)", b"",
                         b"/dev/disk0s1s9 on /mnt3 (apfs, local, read-only)", b"16-1"]
            flow.rd.sh.side_effect = [*responses, b"nodir", b""]
            with self.assertRaises(log.Die):
                flow._reboot_if_auto_dfu()
            llb.assert_not_called()
            self.assertEqual(flow.rd.sh.call_args.args, ("/sbin/umount /mnt3",))
            flow.rd.sh.side_effect = [*responses, b"present", b""]
            llb.return_value.current.return_value = ("illb", None)
            flow._reboot_if_auto_dfu()
            llb.return_value.current.assert_called_once()
            self.assertFalse(any("reboot" in c.args[0] for c in flow.rd.sh.call_args_list))

    def test_rejects_wrong_pair_before_reporting(self):
        from patches.device.n66.ios16.boot_history import inspect_pair
        for block in (b"", self.block(9, "Data16-2"), self.block(8, "Data16-1"),
                      self.block(9, "Data16-1")[:-1] + b"x"):
            self.apfs.volumes.return_value[1] = (9, 30, block)
            with redirect_stderr(io.StringIO()) as output, self.assertRaises(log.Die):
                inspect_pair(self.ctx, self.apfs)
            self.assertNotIn("System s8", output.getvalue())
        self.ctx.slot["data"] = 2
        self.apfs.volumes.reset_mock()
        with self.assertRaises(log.Die):
            inspect_pair(self.ctx, self.apfs)
        self.apfs.volumes.assert_not_called()

    def test_data_modification_can_predate_unmount_and_history(self):
        from patches.device.n66.ios16.boot_history import inspect_pair
        sb = bytearray(self.apfs.volumes.return_value[1][2])
        struct.pack_into("<Q", sb, 0x100, 1797256784 * 10**9)
        struct.pack_into("<Q", sb, 0x40, 1797513969 * 10**9)
        self.apfs.volumes.return_value[1] = (9, 30, self.apfs.with_checksum(sb))
        with redirect_stderr(io.StringIO()) as output:
            inspect_pair(self.ctx, self.apfs)
        system, data = output.getvalue().split("Data s9")
        self.assertIn("最后修改 未知  卸载 未知", system)
        self.assertIn("最后修改 2026-12-14T13:59:44+00:00  卸载 2026-12-17T13:26:09+00:00", data)


class VolumeTests(unittest.TestCase):
    def test_root_dictionary_only(self):
        for n in (8, 11, 100):
            t = config(n)
            before = image(t, f"disk0s1s{n}".encode())
            after = align_root_name(before, t)
            self.assertEqual(len(after), len(before))
            self.assertEqual(after, image(t, f"disk1s{n}".encode()).replace(
                b"</dict>\0", b"</dict>\0\0\0"))
            self.assertEqual(align_root_name(after, t), after)

    def test_wrong_or_ambiguous_dictionary(self):
        t = config()
        raw = image(t, b"disk0s1s8")
        for malformed in (raw + raw, raw.replace(b"rd=disk1s8", b"rd=disk1s9"),
                          raw.replace(b"</dict>", b""), image(t, b"disk0s1s9"), b""):
            with self.assertRaises(ValueError):
                align_root_name(malformed, t)

    def test_reserved_and_conflicting_slices(self):
        for system, data in [(8, 8), (1, 9), (8, 2), (7, 9), (8, 101), (8, 0)]:
            with self.assertRaises(ValueError):
                expected_paths(config(system, data))
        t = config()
        t["bootargs"] += " rd=disk1s1"
        with self.assertRaises(ValueError):
            expected_paths(t)

    def setUp(self):
        self.paths = expected_paths(config())
        self.fstab = [{"name": "name", "value": "fstab"}, entry("System", 1),
                      entry("Data", 64), entry("Preboot", 16)]
        self.tree = [[{"name": "name", "value": "filesystems"}, self.fstab]]

    def test_only_two_new_fields(self):
        before = deepcopy(self.tree)
        bind_fstab(self.tree, self.paths)
        bind_fstab(self.tree, self.paths, verify=True)
        for i, expected in ((1, "/dev/disk1s8"), (2, "/dev/disk1s9")):
            self.assertEqual(self.fstab[i][-1]["value"], expected)
            remove_prop(self.fstab[i], "vol.fs_spec")
        self.assertEqual(before, self.tree)

    def test_no_partial_update_on_bad_data_entry(self):
        add_prop(self.fstab[2], "vol.fs_spec", "/dev/disk1s2", 13, 3)
        before = deepcopy(self.tree)
        with self.assertRaises(ValueError):
            bind_fstab(self.tree, self.paths)
        self.assertEqual(before, self.tree)

    def test_ambiguous_roles(self):
        self.fstab.append(entry("Other", 64))
        with self.assertRaises(ValueError):
            bind_fstab(self.tree, self.paths)

    def test_platform_profiles_are_isolated(self):
        fake = SimpleNamespace(kexts={boot_volumes.APFS: {"CFBundleVersion": boot_volumes.VERSION}})
        for build, other in (("20H392", "20M73"), ("20M73", "20H392")):
            base, size, _ = boot_volumes.BUILDS[build]
            fake.ksegments = lambda _: [{"name": "__TEXT_EXEC", "vm": base, "fs": size, "prot": 5}]
            self.assertEqual(boot_volumes._layout(fake, build).build, build)
            with self.assertRaises(ValueError):
                boot_volumes._layout(fake, other)

    def test_partial_kc_refresh_preserves_pending_ibec(self):
        from core.flow import Flow
        with TemporaryDirectory() as folder:
            flow = Flow.__new__(Flow)
            flow.ctx = SimpleNamespace(t=config(), wk=Path(folder).joinpath, patch_reports={},
                                       im4m_is_fresh=lambda: False)
            flow.sel = patch.select(flow.ctx.t)
            for component in flow.COMPONENTS:
                flow._component_file(component).touch()
            flow._write_manifest()
            path = Path(folder, "boot.json")
            boot = json.loads(path.read_text())
            boot["inputs"].update(iBEC="previous", DT="previous", KC="previous")
            boot["selection"]["dt"].append("dt.old")
            boot["selection"]["ibec"] = ["ibec.previous"]
            boot["patches"] = {"dt.old": {}, "ibec.previous": {}, "rootfs.other": {}}
            path.write_text(json.dumps(boot))
            flow.ctx.patch_reports = {"dt.n66_pcie": {"added": []}}
            flow._write_manifest(refreshed=["DT", "KC"])
            self.assertEqual(flow._stale_components(), ["iBEC"])
            updated = json.loads(path.read_text())
            self.assertNotIn("dt.old", updated["selection"]["dt"])
            self.assertEqual(updated["selection"]["ibec"], ["ibec.previous"])
            self.assertEqual(set(updated["patches"]), {"dt.n66_pcie", "ibec.previous", "rootfs.other"})

    def test_reduced_kc_drops_reports_only_when_rebuilt(self):
        from core.flow import Flow
        with TemporaryDirectory() as folder:
            flow = Flow.__new__(Flow)
            t = config()
            flow.ctx = SimpleNamespace(t=t, wk=Path(folder).joinpath, patch_reports={},
                                       im4m_is_fresh=lambda: False)
            flow.sel = patch.select(t)
            reports = {name: {} for name in t["kc_report_keys"]}
            flow.ctx.patch_reports = {**reports, "kc.touch": {}}
            flow._write_manifest()
            t["features"] = ["core", "pmu"]
            flow.sel = patch.select(t)
            path = Path(folder, "boot.json")
            flow.ctx.patch_reports = {}
            flow._write_manifest(refreshed=["DT"])
            self.assertIn("AppleSN2400Charger", json.loads(path.read_text())["patches"])
            flow.ctx.patch_reports = {"kc.pmu": {"driver": "AppleD2365PMU", "match": "pmu,d2255"}}
            flow._write_manifest(refreshed=["KC"])
            boot = json.loads(path.read_text())
            self.assertEqual(boot["patches"], flow.ctx.patch_reports)
            self.assertNotIn("kc.touch", boot["selection"]["kc"])
            self.assertNotIn("kc.charging", boot["selection"]["kc"])


def cache(*rows):
    return struct.pack("<I16sI", 2, bytes(16), len(rows)) + b"".join(rows)


class TouchTests(unittest.TestCase):
    def test_n66_only_filters_empty_services(self):
        from patches.device.t7000.ios16.impl.rootfs import backboardd as shared
        data = bytearray(0x81000)
        struct.pack_into("<I", data, shared.SITE, shared._bl(shared.SITE, shared.BS_MAP))
        for offset, old, _ in shared.INPUT_DETECTION:
            struct.pack_into("<I", data, offset, old)
        n66 = shared.compact_services(data)
        n56 = shared.patch_data(data)
        self.assertEqual([i for i, (a, b) in enumerate(zip(data, n66)) if a != b], [shared.SITE])
        for offset, old, new in shared.INPUT_DETECTION:
            self.assertEqual(struct.unpack_from("<I", n66, offset)[0], old)
            self.assertEqual(struct.unpack_from("<I", n56, offset)[0], new)
        with self.assertRaises(ValueError):
            shared.compact_services(n66)

    def test_stock_panels_match_runtime_and_device_tree_names(self):
        from patches.device.s8000.models import n66
        from patches.device.s8000.ios16.impl.kc.touch_personality import validate
        from patches.device.t7000.ios16.impl.kc.touch_personality import KEXT
        entries = {name: {"CFBundleIdentifier": KEXT, "IOClass": "AppleMultitouchN1SPI",
                          "IOProviderClass": "AppleARMSPIDevice", "IONameMatch": [compat],
                          "mt-merge-personality": merge} for name, (compat, merge) in n66.TOUCH_PANELS.items()}
        validate(entries, n66)
        for raw, expected in ((b"multi-touch,n66\x002\0", "C1F5C,1"), (b"multi-touch,n66,2\0", "C1F5C,2")):
            key = raw.split(b"\0")[0].decode()
            selected = [p for p in entries.values() if key in p["IONameMatch"]]
            self.assertEqual([p["mt-merge-personality"] for p in selected], [expected])
        selected[0]["mt-merge-personality"] = "C1F5C,1"
        with self.assertRaises(ValueError):
            validate(entries, n66)


class N66TrustCacheTests(unittest.TestCase):
    def test_camera_preserves_both_sidecars_and_adds_four_plugins(self):
        old = [bytes.fromhex(p.STOCK_CDHASH + "02000000") for p in camera.CACHES]
        new = [bytes.fromhex(p.PATCHED_CDHASH + "02000000") for p in camera.CACHES]
        plugins = [bytes.fromhex(row[1] + "02000000") for row in camera.PLUGINS.values()]
        result = trustcache.merge([("OS", cache(*old))], n66_camera=True)
        self.assertEqual(result[24:], b"".join(sorted(old + new + plugins)))
        self.assertEqual(len(result), 24 * 9)
        self.assertEqual(result, trustcache.merge([("OS", result)], n66_camera=True))
        with self.assertRaises(ValueError):
            trustcache.merge([("OS", cache(old[0]))], n66_camera=True)

    def test_actuator_keeps_plugin_attributes_and_stock_entry(self):
        old = bytes.fromhex(actuator.STOCK_CDHASH + "02000200")
        new = bytes.fromhex(actuator.PATCHED_CDHASH + "02000200")
        self.assertEqual(trustcache.merge([("OS", cache(old))])[24:], old)
        result = trustcache.merge([("OS", cache(old))], n66_actuator=True)
        self.assertEqual(result[24:], b"".join(sorted([old, new])))
        with self.assertRaises(ValueError):
            trustcache.merge([("OS", cache(old[:-2] + bytes(2)))], n66_actuator=True)

    def test_backboardd_preserves_stock_attributes_and_requires_source(self):
        old = bytes.fromhex(backboardd.STOCK_CDHASH + "02000100")
        new = bytes.fromhex(backboardd.PATCHED_CDHASH + "02000100")
        result = trustcache.merge([("OS", cache(old))], n66_backboardd=True)
        self.assertEqual(result[24:], b"".join(sorted([old, new])))
        for rows in [(bytes(24),), (old[:-2] + b"\0\0",), (old, new[:-1] + b"x")]:
            with self.assertRaises(ValueError):
                trustcache.merge([("OS", cache(*rows))], n66_backboardd=True)

    def test_builder_selected(self):
        config = target.load("n66-ios16")
        self.assertTrue(config["full_trustcache"])
        self.assertIs(importlib.import_module(config["trustcache_builder"]), trustcache)

    def test_stock_entries_only(self):
        a = bytes(20) + bytes([2, 0, 1, 0])
        b = bytes([1]) * 20 + bytes([2, 0, 2, 0])
        inputs = [("OS", cache(b, a)), ("System", cache(b)), ("App", cache(a))]
        result = trustcache.merge(inputs)
        self.assertEqual(result, trustcache.merge(reversed(inputs)))
        self.assertEqual(result[20:], struct.pack("<I", 2) + a + b)

    def test_reject_incomplete_or_conflicting_cache(self):
        row = bytes(24)
        for bad in (b"", cache(), cache(row)[:-1], cache(row, row[:-1] + b"x")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                trustcache.merge([("OS", bad)])

    def test_agx_entry_is_optional_and_deduplicated(self):
        old = bytes(24)
        row = bytes.fromhex(agx.CDHASH + "02000000")
        result = trustcache.merge([("OS", cache(old))], n66_agx=True)
        self.assertEqual(result[24:], old + row)
        self.assertEqual(result, trustcache.merge([("OS", result)], n66_agx=True))
        with self.assertRaises(ValueError):
            trustcache.merge([("OS", cache(row[:-1] + b"x"))], n66_agx=True)

    def test_telephony_preserves_stock_and_requires_matching_source(self):
        old = bytes.fromhex(telephony.STOCK_CDHASH + "02000000")
        new = bytes.fromhex(telephony.PATCHED_CDHASH + "02000000")
        result = trustcache.merge([("OS", cache(old))], n66_telephony=True)
        self.assertEqual(result[20:], struct.pack("<I", 2) + b"".join(sorted([old, new])))
        for rows in [(bytes(24),), (old[:-1] + b"x",), (old, new[:-1] + b"x")]:
            with self.assertRaises(ValueError):
                trustcache.merge([("OS", cache(*rows))], n66_telephony=True)


class LocalShell:
    def __init__(self, root):
        self.root = root
        self.mounts = b"/dev/disk0s1s8 on /mnt6 (apfs, local)\n"
        self.sync = Mock()
        self.mount = Mock()
        self.copy_tree = Mock()
        self.commands = []

    def sh(self, command, data=None, check=True, timeout=None):
        self.commands.append(command)
        if command == "/bin/sh -e":
            command = "set -e\n" + data.decode()
            data = None
        if command == "/sbin/mount":
            return self.mounts
        if command.startswith('/usr/sbin/chown 0:0 "'):
            command = command.split(" && ", 1)[1].removesuffix(" && sync")
        if sys.platform != "darwin":
            command = command.replace("/usr/bin/stat -f %z", "stat -c %s")
            command = command.replace("/usr/bin/stat -f %d", "stat -c %d")
            command = command.replace("/usr/bin/stat -f '%Lp'", "stat -c %a")
            command = command.replace('/usr/bin/stat -f "%z"', "stat -c %s")
            command = command.replace("/usr/bin/stat -f '%Y'", "readlink")
        for name in ("mnt1", "mnt6", "mnt3", "mnt7"):
            command = command.replace("/" + name, shlex.quote(str(self.root / name)))
        result = subprocess.run(["/bin/sh", "-c", command], cwd=self.root, input=data, capture_output=True)
        if check and result.returncode:
            raise RuntimeError(f"{command}: {result.stderr!r}")
        return result.stdout

    def deploy_path(self, source, dest, uid=None, gid=None):
        if not dest.startswith("/mnt6/") and dest != "/mnt6":
            raise AssertionError(dest)
        if Path(source).is_file():
            shutil.copyfile(source, self.root / dest[1:])
        else:
            shutil.copytree(source, self.root / dest[1:], symlinks=True, dirs_exist_ok=True)


def put(path, payload, executable=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    if executable:
        path.chmod(0o755)


class ActuatorTests(unittest.TestCase):
    def test_mediaexperience_receives_orb_rules_and_preserves_new_sounds(self):
        ringer = "SystemSoundRingerSettings.plist"
        patterns = "SystemSoundVibrationPatterns.plist"
        rule = {"RingVibrateIgnore,SilentVibrateIgnore,RingerSwitchIgnore": ["Vibrate"]}
        wave = {"Atoms": [{"Type": "Minitap", "Amplitude": 1.0, "StartTime": 0.0}]}
        native = {ringer: plistlib.dumps({"OrbPeek_Haptic": rule}),
                  patterns: plistlib.dumps({"OrbPeek_Haptic": wave})}
        default = {ringer: plistlib.dumps({"NewAlert": {}}), patterns: plistlib.dumps({}),
                   "CategoryMinimumVolumes.plist": b"unchanged"}
        with mock_patch.object(resources, "_group", side_effect=[native, default]):
            files = actuator.sound_files(Path("native"), Path("os"))
        root = resources.MEDIA_EXPERIENCE + "/N66/"
        self.assertEqual(plistlib.loads(files[root + ringer]), {"NewAlert": {}, "OrbPeek_Haptic": rule})
        self.assertEqual(plistlib.loads(files[root + patterns])["OrbPeek_Haptic"], wave)
        self.assertEqual(files[root + "CategoryMinimumVolumes.plist"], b"unchanged")

    def test_n66_routes_share_n71_factories_but_keep_the_model_name(self):
        raw = bytearray(0x499700)
        entries = [(actuator.N66, "7f", "69"), (0x498cc4, "4e04", "f903"),
                   (0x49902e, "3508", "ce05"), (0x4996c0, "6d", "65")]
        for offset, old, shared in entries:
            width = len(bytes.fromhex(old))
            raw[offset:offset+width] = bytes.fromhex(old)
            raw[offset+2*width:offset+3*width] = bytes.fromhex(shared)
        raw[0xf7aa4:0xf7aac] = bytes.fromhex("ffa30039ff2f00b9")
        raw[0xf7da8:0xf7dac] = bytes.fromhex("c10d8052")
        expected = raw[:]
        for offset, _, shared in entries:
            expected[offset:offset+len(bytes.fromhex(shared))] = bytes.fromhex(shared)
        expected[0xf7aa4:0xf7aac] = bytes.fromhex("f403002aff7f0529")
        expected[0xf7da8:0xf7dac] = bytes.fromhex("e103142a")
        with mock_patch.object(actuator, "STOCK_SHA256", hashlib.sha256(raw).hexdigest()), \
                mock_patch.object(actuator, "PATCHED_SHA256", hashlib.sha256(expected).hexdigest()), \
                mock_patch.object(actuator, "rehash_macho", return_value=[(bytes.fromhex(actuator.PATCHED_CDHASH), 2)]):
            self.assertEqual(actuator.build(raw), expected)
            with self.assertRaises(ValueError):
                actuator.build(bytes(len(raw)))

    def test_actuator_updates_boot_input_only_after_deployment(self):
        from core.flow import Flow
        with TemporaryDirectory() as folder:
            flow = Flow.__new__(Flow)
            flow.ctx = SimpleNamespace(t=config(), wk=Path(folder).joinpath, im4m_is_fresh=lambda: False)
            flow.sel = patch.select(flow.ctx.t)
            step = next(p for p in flow.sel["rootfs"] if p.id == actuator.PATCH_ID)
            marker = Path(folder, ".checkpoints", step.id)
            before = flow._component_inputs()
            put(marker, (actuator.PREVIOUS_SHA256 + "-mediaexperience-1").encode())
            self.assertEqual(before, flow._component_inputs())
            marker.write_text(flow._marker_version(step))
            after = flow._component_inputs()
            self.assertEqual([k for k in before if before[k] != after[k]], ["TC"])

    def test_update_verify_and_restore_known_plugin_only(self):
        with TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            rd = LocalShell(root)
            ctx = SimpleNamespace(ssh=rd, t=config(), install_images={"os": root / "os"})
            dest = root / actuator.DEST[1:]
            put(root / "os" / actuator.FILE, b"stock")
            put(dest, b"unknown")
            with self.assertRaises(ValueError):
                actuator.deploy(ctx, True)
            self.assertFalse(actuator.deploy(ctx, False))
            self.assertEqual(dest.read_bytes(), b"unknown")
            put(dest, b"stock")
            with mock_patch.object(actuator, "STOCK_SHA256", hashlib.sha256(b"stock").hexdigest()), \
                    mock_patch.object(actuator, "PREVIOUS_SHA256", hashlib.sha256(b"old").hexdigest()), \
                    mock_patch.object(actuator, "PATCHED_SHA256", hashlib.sha256(b"patched").hexdigest()), \
                    mock_patch.object(actuator, "build", return_value=b"patched") as build:
                self.assertTrue(actuator.deploy(ctx, True))
                self.assertEqual(dest.read_bytes(), b"patched")
                self.assertFalse(actuator.deploy(ctx, True))
                self.assertTrue(actuator.deploy(ctx, False))
                self.assertEqual(dest.read_bytes(), b"stock")
                put(dest, b"old")
                self.assertTrue(actuator.deploy(ctx, True))
                build.assert_called_with(b"stock")
                self.assertEqual(dest.read_bytes(), b"patched")
                put(dest, b"old")
                self.assertTrue(actuator.deploy(ctx, False))
                self.assertEqual(dest.read_bytes(), b"stock")
                rd.mounts = b"/dev/disk0s1s1 on /mnt6 (apfs, local)\n"
                with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
                    actuator.deploy(ctx, True)


class BackboarddTests(unittest.TestCase):
    def test_update_only_known_files_and_check_before_rename(self):
        with TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            rd = LocalShell(root)
            ctx = SimpleNamespace(ssh=rd, t=config())
            dest = root / backboardd.DEST[1:]
            put(dest, b"unknown")
            with self.assertRaises(ValueError):
                backboardd.deploy(ctx)
            self.assertEqual(dest.read_bytes(), b"unknown")
            put(dest, b"stock")
            patched = hashlib.sha256(b"patched").hexdigest()
            with mock_patch.object(backboardd, "PATCHED_SHA256", patched), \
                    mock_patch.object(backboardd, "build", side_effect=lambda _, p: p.write_bytes(b"patched")):
                with mock_patch.object(rd, "deploy_path", side_effect=lambda src, dst: put(root / dst[1:], b"short")):
                    with self.assertRaises(ValueError):
                        backboardd.deploy(ctx)
                self.assertEqual(dest.read_bytes(), b"stock")
                self.assertTrue(backboardd.deploy(ctx))
                self.assertFalse(backboardd.deploy(ctx))
                self.assertEqual(dest.read_bytes(), b"patched")
                self.assertEqual(list(dest.parent.iterdir()), [dest])


class MetalTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name).resolve()
        self.ctx = SimpleNamespace(ssh=LocalShell(root), t=config())
        self.bundle = root / agx.BUNDLE
        self.dest = root / "mnt6" / agx.EXT[1:] / agx.BUNDLE
        (self.dest.parent / "AGXMetalA11.bundle").mkdir(parents=True)
        put(self.bundle / agx.NAME, b"binary\0", True)
        put(self.bundle / "Info.plist", b"resource")
        digest = hashlib.sha256(b"Info.plist\0" + hashlib.sha256(b"resource").digest()).hexdigest()
        for key, value in (("SHA256", hashlib.sha256(b"binary\0").hexdigest()), ("RESOURCES", digest)):
            override = mock_patch.object(agx, key, value)
            override.start()
            self.addCleanup(override.stop)

    def test_install_recheck_and_preserve_unknown_content(self):
        self.assertTrue(agx.deploy(self.ctx, self.bundle))
        self.assertFalse(agx.deploy(self.ctx, self.bundle))
        (self.dest / agx.NAME).write_bytes(b"other")
        with self.assertRaises(ValueError):
            agx.deploy(self.ctx, self.bundle)
        self.assertEqual((self.dest / agx.NAME).read_bytes(), b"other")

    def test_bad_source_or_wrong_mount_never_writes(self):
        self.ctx.ssh.mounts = b"/dev/disk0s1s1 on /mnt6 (apfs, local)\n"
        with self.assertRaises(SystemExit):
            agx.deploy(self.ctx, self.bundle)
        (self.bundle / "Info.plist").write_bytes(b"changed")
        with self.assertRaises(ValueError):
            agx.deploy(self.ctx, self.bundle)
        self.assertFalse(self.dest.exists())


class TelephonyTests(unittest.TestCase):
    def setUp(self):
        from core.ramdisk import Ramdisk

        class CacheShell(LocalShell):
            read_range = Ramdisk.read_range
            write_range = Ramdisk.write_range

            def sh(self, command, data=None, check=True, **kwargs):
                return super().sh(command.removesuffix(" && sync"), data, check)

        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name).resolve()
        self.ctx = SimpleNamespace(ssh=CacheShell(root), t={
            "mounts": {"system_b": 8, "data_b": 9}, "slices": {"system": 1, "data": 2}})
        self.dest = root / cry.STORE[1:] / "OS" / telephony.FILE
        self.original = bytes(104) + b"ab"
        put(self.dest, self.original)
        edits = [dict(offset=104, before="61", after="63"), dict(offset=105, before="62", after="64")]
        self.plan = dict(files=[dict(uuid="00" * 16, code_edits=edits[:1], hash_edits=edits[1:])],
                         trustcache_entries=[])
        self.updated = bytes(104) + b"cd"
        for field, payload in (("STOCK_SHA256", self.original), ("PATCHED_SHA256", self.updated)):
            override = mock_patch.object(telephony, field, hashlib.sha256(payload).hexdigest())
            override.start()
            self.addCleanup(override.stop)

    def test_camera_disable_restores_both_sidecars_and_handles_partial_retry(self):
        self.ctx.install_images = {"cryptex_os": Path("os")}
        plans = []
        paths = []
        for profile in camera.CACHES:
            profile = camera.CacheFile(profile.FILE, telephony.STOCK_SHA256, telephony.PATCHED_SHA256,
                                       profile.STOCK_CDHASH, profile.PATCHED_CDHASH)
            plans.append((profile, self.plan))
            path = self.ctx.ssh.root / cry.STORE[1:] / "OS" / profile.FILE
            put(path, self.updated)
            paths.append(path)
        with mock_patch.object(camera, "plans", return_value=plans):
            camera.restore(self.ctx)
            self.assertEqual([p.read_bytes() for p in paths], [self.original] * 2)
            paths[1].write_bytes(self.updated)
            camera.restore(self.ctx)
            self.assertEqual(paths[1].read_bytes(), self.original)
            paths[0].write_bytes(b"unknown")
            with self.assertRaises(ValueError):
                camera.restore(self.ctx)
            self.assertEqual(paths[0].read_bytes(), b"unknown")

    def test_interruption_preserves_original_and_retry_is_idempotent(self):
        rd = self.ctx.ssh
        write = rd.write_range

        def interrupt(path, offset, data):
            if offset == 105:
                raise RuntimeError("interrupted")
            write(path, offset, data)

        with mock_patch.object(rd, "write_range", interrupt), self.assertRaisesRegex(RuntimeError, "interrupted"):
            telephony.deploy(self.ctx, self.plan)
        self.assertEqual(self.dest.read_bytes(), self.original)
        self.assertEqual(list(self.dest.parent.iterdir()), [self.dest])
        self.assertTrue(telephony.deploy(self.ctx, self.plan))
        self.assertEqual(self.dest.read_bytes(), self.updated)
        self.assertFalse(telephony.deploy(self.ctx, self.plan))

    def test_preserves_other_edits_and_rejects_links(self):
        self.dest.write_bytes(b"other")
        with self.assertRaises(ValueError):
            telephony.deploy(self.ctx, self.plan)
        self.assertEqual(self.dest.read_bytes(), b"other")
        backup = self.dest.rename(self.dest.with_suffix(".orig"))
        self.dest.symlink_to(backup.name)
        with self.assertRaises(RuntimeError):
            telephony.deploy(self.ctx, self.plan)

    def test_radio_reversible_and_independent_of_telephony(self):
        from patches.device.n66.ios16.impl.rootfs import radio
        path = self.dest.with_suffix(".31")
        put(path, self.original)
        profile = SimpleNamespace(FILE=radio.FILE, STOCK_SHA256=telephony.STOCK_SHA256,
                                  PATCHED_SHA256=telephony.PATCHED_SHA256)
        plan = deepcopy(self.plan)
        for restore, expected in ((False, self.updated), (True, self.original)):
            self.assertTrue(telephony.deploy(self.ctx, plan, profile=profile, restore=restore))
            self.assertFalse(telephony.deploy(self.ctx, plan, profile=profile, restore=restore))
            self.assertEqual(path.read_bytes(), expected)
            self.assertEqual(self.dest.read_bytes(), self.original)
        self.assertEqual(plan, self.plan)
        path.write_bytes(b"custom")
        with self.assertRaises(ValueError):
            telephony.deploy(self.ctx, plan, profile=profile, restore=True)
        self.assertEqual(path.read_bytes(), b"custom")

    def test_radio_profile_and_companion_entry(self):
        from patches.device.n66.ios16.impl.rootfs import radio
        stock = bytes.fromhex(radio.STOCK_CDHASH + "02000000")
        updated = bytes.fromhex(radio.PATCHED_CDHASH + "02000000")
        both = trustcache.merge([("D21", cache(stock))], n66_radio=True)
        self.assertEqual(both[24:], b"".join(sorted([stock, updated])))
        self.assertEqual(trustcache.merge([("D21", cache(stock))])[24:], stock)
        with self.assertRaises(ValueError):
            trustcache.merge([("D21", cache(bytes(24)))], n66_radio=True)
        address, before, after = radio.EDITS[0]
        self.assertEqual(address, 0x1F03BD4E4 + 0x23 - 0x21)
        self.assertEqual(0x1F0363E3C + 4 * int(after, 16), 0x1F0364114)
        self.assertEqual(0x1F0363E3C + 4 * int(before, 16), 0x1F03640B0)


class BasebandTests(unittest.TestCase):
    def test_selection(self):
        t = config()
        self.assertTrue({"baseband", "audio", "vibration"} <= set(t["features"]))
        selected = patch.select({**t, "features": [f for f in t["features"] if f not in ("audio", "vibration")]})
        kc = [p.id for p in selected["kc"]]
        fs = [p.id for p in selected["rootfs"]]
        self.assertEqual(kc[-3:], ["kc.n66_system_volume", "kc.n66_baseband", "kc.n66_wlan"])
        self.assertNotIn("rootfs.factorydata", fs)
        self.assertLess(fs.index("rootfs.n66_telephony"), fs.index("rootfs.n66_baseband"))
        self.assertLess(fs.index("rootfs.n66_baseband"), fs.index("rootfs.n66_kernelcache"))

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.rd = LocalShell(root)
        self.rd.mounts += b"/dev/disk0s1s1 on /mnt1 (apfs, local, read-only)\n"
        self.ctx = SimpleNamespace(t=config(), ssh=self.rd, installation=Mock())
        self.src, self.dest = root / "mnt1", root / "mnt6"
        put(self.src / "System/Library/CoreServices/SystemVersion.plist",
            plistlib.dumps({"ProductBuildVersion": "19H422"}))
        for path in (self.src, self.dest):
            (path / baseband.FACTORY).mkdir(parents=True)
        self.carrier = "Test.bundle/overrides_N66_N71.plist"
        (self.dest / baseband.CARRIER_BUNDLES / "Test.bundle").mkdir(parents=True)
        for name in baseband.PERSONALIZED:
            put(self.src / baseband.PATHS[0] / name, name.encode())

    def test_personalized_pair_and_additive_deploy(self):
        before = {p: p.read_bytes() for p in self.src.rglob("*") if p.is_file()}
        for _ in range(2):
            baseband.deploy(self.ctx, {"Options.plist": b"", "apps.mbn": b"stock"}, {self.carrier: b"test"})
        for relative in baseband.PATHS:
            self.assertEqual((self.dest / relative / "sbl1.mbn").read_bytes(), b"sbl1.mbn")
            self.assertEqual((self.dest / relative / "apps.mbn").read_bytes(), b"stock")
        self.assertEqual((self.dest / baseband.CARRIER_BUNDLES / self.carrier).read_bytes(), b"test")
        self.assertFalse(list(self.dest.glob(".n66-carriers-*")))
        self.assertEqual(before, {p: p.read_bytes() for p in self.src.rglob("*") if p.is_file()})
        self.assertFalse(any("/mnt3" in s for s in self.rd.commands))

    def test_incomplete_or_conflicting_pairs(self):
        first, second = (self.src / x for x in baseband.PATHS)
        put(second / "sbl1.mbn", b"other")
        (first / "sbl1.mbn").rename(first / "other")
        self.assertIsNone(baseband._pair(self.rd, ["/mnt1"]))
        put(first / "sbl1.mbn", b"sbl")
        put(second / "bbticket.der", b"ticket")
        with self.assertRaises(ValueError):
            baseband.native_files(self.ctx)

    def test_refuses_writable_source_or_nested_destination(self):
        self.rd.mounts = self.rd.mounts.replace(b", read-only", b"")
        with self.assertRaises(ValueError):
            baseband.native_files(self.ctx)
        self.rd.mounts += b"/dev/disk0s1s4 on /mnt6/usr (apfs, local)\n"
        with self.assertRaises(log.Die):
            baseband.deploy(self.ctx, {}, {})


class ResourceTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.system = root / "mnt6"
        self.rd = LocalShell(root)
        self.ctx = SimpleNamespace(ssh=self.rd, t={"slices": DEVICE["slices"],
                                  "mounts": {"system_b": 8, "data_b": 9}})
        put(self.system / "System/Library/CoreServices/SystemVersion.plist",
            plistlib.dumps({"ProductBuildVersion": "20H392"}))
        (self.system / "usr/libexec").mkdir(parents=True)
        (self.system / "usr/share/firmware").mkdir(parents=True)
        self.link = self.system / resources.LINK
        self.wifi = resources.WIFI + "/C-4350__s-C2/pinotnoir.trx"
        self.files = {"usr/libexec/seputil": b"original", "usr/libexec/keybagd": b"daemon",
                      self.wifi: b"wifi\0payload"}

    def test_stock_repair_is_additive_and_repeatable(self):
        put(self.system / "usr/libexec/keybagd", b"daemon", executable=True)
        self.rd.mounts = self.rd.mounts.replace(b"local", b"local, read-only")
        missing = resources.reconcile(self.ctx, self.files, verify_only=True)
        self.assertCountEqual(missing, [resources.LINK, self.wifi, "usr/libexec/seputil"])
        self.assertFalse(self.link.is_symlink())
        with self.assertRaises(log.Die):
            resources.reconcile(self.ctx, self.files)
        self.rd.mounts = self.rd.mounts.replace(b", read-only", b"")
        self.assertEqual(resources.reconcile(self.ctx, self.files), missing)
        self.assertEqual(self.link.read_bytes(), b"original")
        self.assertEqual((self.system / self.wifi).read_bytes(), self.files[self.wifi])
        self.assertEqual(resources.reconcile(self.ctx, self.files), [])
        self.rd.sync.assert_called_once()
        self.assertFalse(any("/mnt3" in cmd for cmd in self.rd.commands))

    def test_driverkit_cache_and_both_firmware_variants(self):
        (self.system / resources.DRIVERKIT).mkdir(parents=True)
        stock = self.system / resources.FIRMWARE / "C-4357__s-B1/pegasuse.trx"
        put(stock, b"d21")
        files = {resources.DK_CACHE: b"driverkit", **{
            f"{resources.FIRMWARE}/{chip}/pinotnoir.trx": chip.encode() for chip in resources.WIFI_CHIPS}}
        self.link.symlink_to("seputil")
        self.assertCountEqual(resources.reconcile(self.ctx, files), files)
        self.assertEqual((self.system / resources.DK_CACHE).stat().st_mode & 0o777, 0o755)
        self.assertEqual(resources.reconcile(self.ctx, files), [])
        self.assertEqual(stock.read_bytes(), b"d21")
        self.assertFalse(any("preboot" in cmd.lower() or "/mnt3" in cmd for cmd in self.rd.commands))

    def test_driverkit_refuses_unexpected_links_before_writing(self):
        library = self.system / resources.DRIVERKIT
        library.mkdir(parents=True)
        (library / "dyld").symlink_to(self.system / "usr/libexec", target_is_directory=True)
        with self.assertRaises(log.Die):
            resources.reconcile(self.ctx, {self.wifi: b"firmware", resources.DK_CACHE: b"cache"})
        self.assertFalse((self.system / self.wifi).exists())
        self.assertFalse((self.system / resources.DK_CACHE).exists())

    def test_wireless_inventory_rejects_invalid_cache(self):
        source = self.system.parent / "cryptex"
        put(source / resources.DK_CACHE, b"unexpected cache")
        with self.assertRaises(log.Die):
            resources.wifi_inventory(self.system, self.system, source)

    def test_bluetooth_without_wifi_or_system_link(self):
        (self.system / "usr/sbin").mkdir()
        files = {name: b"bluetooth" for name in resources.BLUETOOTH}
        self.assertCountEqual(resources.reconcile(self.ctx, files, system_link=False), files)
        self.assertFalse(self.link.is_symlink())
        self.assertFalse((self.system / resources.WIFI).exists())
        for name in files:
            self.assertTrue((self.system / name).stat().st_mode & 0o111)

    def test_conflict_stops_before_first_write(self):
        dest = self.system / self.wifi
        put(dest, b"custom")
        with self.assertRaises(log.Die):
            resources.reconcile(self.ctx, self.files)
        self.assertFalse((self.system / "usr/libexec/seputil").exists())
        self.assertEqual(dest.read_bytes(), b"custom")
        dest.unlink()
        dest.parent.rmdir()
        dest.parent.symlink_to(self.system / "usr/libexec", target_is_directory=True)
        with self.assertRaises(log.Die):
            resources.reconcile(self.ctx, self.files)
        self.assertFalse(self.link.is_symlink())

    def test_unexpected_service_link_or_short_write_is_not_committed(self):
        self.link.symlink_to("../other")
        with self.assertRaises(log.Die):
            resources.reconcile(self.ctx, self.files)
        self.link.unlink()
        run = self.rd.sh
        self.rd.sh = lambda cmd, data=None, **kw: run(cmd, data=data[:-1] if data else None, **kw)
        with self.assertRaises(log.Die):
            resources.reconcile(self.ctx, self.files)
        self.assertEqual(list(self.link.parent.iterdir()), [])
        self.rd.sh = run
        resources.reconcile(self.ctx, self.files)
        self.assertEqual(self.link.read_bytes(), b"original")


class FinishTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.system = self.root / "mnt6"
        self.data = self.root / "mnt3"
        self.rd = LocalShell(self.root)
        self.ctx = SimpleNamespace(ssh=self.rd, installation=Mock(), wk=self.root.joinpath,
                                   slot={"id": "16-1", "system": 8, "data": 9},
                                   t={"device": {"id": "n66"}, "slices": {"system": 1, "data": 2, "xart": 3, "preboot": 6},
                                      "mounts": {"system_b": 8, "data_b": 9}, "build": "20H392"})
        self.images = self.ctx.install_images = {k: self.root / k for k in ("os", "cryptex_os", "cryptex_app")}
        system = self.images["os"]
        self.ctx.donor_dir = None
        self.ctx.patch_reports = {}
        def limits(size):
            services = {}
            for _, _, name, key in WEB_CONTENT_LIMITS:
                services.setdefault(name, {"JetsamPriority": 180 if size == 1536 else 18})[key] = size
            return {"Override": services}

        original = {"Version4": {
            "XPCService": limits(1024),
            "PListDevice": {"MemoryCapacity": "2048"},
            "System": {"Override": {"Global": {"KernelHighWaterMark": 80, "UserReclaimableLimit": 55,
                                                 "DarkBootSystemUIHardLimit": 90}}},
            "Daemon": {"Override": {"logd": {"JetsamPriority": 18}, "legacy": {"JetsamPriority": 14}}}}}
        self.native = plistlib.dumps(original)
        self.jetsam = self.system / JETSAM.format("N66")
        put(self.root / "mnt1" / JETSAM.format("N66"), self.native)
        put(system / JETSAM.format("N66"), self.native)
        self.ctx.n66_jetsam_base = plistlib.dumps({"Version4": {
            "XPCService": limits(1536),
            "System": {"Override": {"Global": {"DarkBootSystemUIHardLimit": 110}}},
            "Daemon": {"Override": {"logd": {"JetsamPriority": 180}, "new": {"JetsamPriority": 140}}}}})
        (system / "private/preboot").mkdir(parents=True)
        (system / "System/Cryptexes").mkdir(parents=True)
        for name in ("System/Cryptexes/OS", "System/Cryptexes/App"):
            (system / name).symlink_to(cry.LINKS[name][0])
        put(system / "System/Library/CoreServices/SystemVersion.plist",
            plistlib.dumps({"ProductBuildVersion": "20H392"}))
        put(system / "System/Library/Caches/com.apple.kernelcaches/kernelcache", b"kernel")
        put(self.root / "kc.lzss", b"kernel")
        put(self.data / ".refract-slot", b"16-1\n")
        self.bag = self.data / "keybags/systembag.kb"
        put(self.bag, b"fixture")
        for sub in ("mobile", "db"):
            (self.data / sub).mkdir()
        files, binaries = self.ctx.n66_boot_files = {}, {}
        for name in ("usr/lib/dyld", "sbin/launchd", cry.APP_FILE):
            image = self.images["cryptex_app"] if name == cry.APP_FILE else system
            put(image / name, name.encode(), executable=True)
            binaries[name] = hashlib.sha256(name.encode()).digest()
        (self.images["cryptex_app"] / "System/Library").mkdir(parents=True)
        for i, suffix in enumerate(("", ".01", ".02.dylddata", ".symbols")):
            uuid = bytes([i + 1]) * 16
            payload = b"dyld_v1   arm64\0".ljust(88, b"\0") + uuid + b"data"
            name = cry.MAIN + suffix
            put(self.images["cryptex_os"] / cry.CACHE / name, payload)
            files[name] = len(payload), uuid
        self.store = self.root / cry.STORE[1:]
        self.old = self.root / cry.LEGACY[1:]

    def legacy(self):
        self.rd.deploy_path(self.images["os"], "/mnt6")
        for name in ("OS", "App"):
            self.rd.deploy_path(self.images["cryptex_" + name.lower()], cry.LEGACY + "/" + name)
        (self.system / cry.CACHE).symlink_to(cry.LINKS[cry.CACHE][0])

    def check_links(self):
        for name, (_, target) in cry.LINKS.items():
            link = self.system / name
            self.assertEqual(str(link.readlink()), target)
            self.assertTrue(link.resolve(strict=True).is_relative_to(self.store))
        self.assertTrue((self.system / cry.CACHE / cry.MAIN).is_file())

    def test_new_stream_does_not_use_preboot(self):
        BaseStream().apply(self.ctx)
        self.assertEqual(self.store.stat().st_mode & 0o777, 0o755)
        self.assertFalse(self.old.exists())
        self.check_links()
        Finish().apply(self.ctx)
        self.rd.copy_tree.assert_not_called()
        self.ctx.installation.mount.assert_not_called()

    def test_data_marker_does_not_hide_missing_systembag(self):
        self.legacy()
        self.bag.unlink()
        self.bag.parent.rmdir()
        with redirect_stderr(io.StringIO()) as output, self.assertRaises(log.Die):
            Finish().apply(self.ctx)
        self.assertIn("Data s9：缺少 keybags 目录", output.getvalue())
        self.assertIn("Recovery", output.getvalue())
        self.rd.copy_tree.assert_not_called()
        self.assertFalse((self.data / "keybags").exists())
        self.assertEqual((self.data / ".refract-slot").read_bytes(), b"16-1\n")

    def test_missing_bag_never_triggers_shared_sep_initialization(self):
        self.legacy()
        (self.data / ".refract-slot").unlink()
        self.bag.unlink()
        self.ctx.n66_selected_data = self.ctx.n66_new_data = "12" * 16
        for mode in ("none", "encrypted"):
            self.ctx.t["data_protection"] = mode
            with self.subTest(mode=mode), mock_patch("patches.lib.systembag.ensure_systembag") as ensure, \
                    redirect_stderr(io.StringIO()), self.assertRaises(log.Die):
                Finish().apply(self.ctx)
            ensure.assert_not_called()
        self.rd.copy_tree.assert_not_called()
        self.assertFalse(self.bag.exists())

    def test_used_data_without_valid_marker_cannot_reinitialize(self):
        self.legacy()
        marker = self.data / ".refract-slot"
        marker.unlink()
        for case in ("missing", "wrong", "link"):
            if case == "wrong":
                marker.write_text("16-2")
            if case == "link":
                marker.unlink()
                marker.symlink_to("not-found")
            for fn in (Finish().apply, Finish().validate_checkpoint):
                with self.subTest(case=case, fn=fn), redirect_stderr(io.StringIO()), self.assertRaises(log.Die):
                    fn(self.ctx)
        self.rd.copy_tree.assert_not_called()

    def test_systembag_is_not_created_over_abnormal_state_or_used_data(self):
        from unittest.mock import patch as mock_patch
        self.legacy()
        pending = self.bag.with_suffix(".kb.writing")
        for marked, case in ((False, "pending"), (False, "link"), (True, "nofile")):
            with self.subTest(marked=marked, case=case):
                marker = self.data / ".refract-slot"
                marker.unlink(missing_ok=True)
                if marked:
                    put(marker, b"16-1\n")
                self.bag.unlink(missing_ok=True)
                pending.unlink(missing_ok=True)
                if case == "pending":
                    pending.touch()
                elif case == "link":
                    self.bag.symlink_to(self.data)
                with mock_patch("patches.lib.systembag.ensure_systembag") as ensure, \
                        redirect_stderr(io.StringIO()), self.assertRaises(log.Die):
                    Finish().apply(self.ctx)
                ensure.assert_not_called()
                self.rd.copy_tree.assert_not_called()

    def test_new_data_keeps_keybags_out_of_template_copy(self):
        self.legacy()
        self.ctx.n66_selected_data = self.ctx.n66_new_data = "12" * 16
        (self.data / ".refract-slot").unlink()
        with redirect_stderr(io.StringIO()) as output:
            Finish().apply(self.ctx)
        self.rd.copy_tree.assert_called_once_with("/mnt6/private/var", "/mnt3", exclude=("./keybags",))
        self.assertNotIn("Recovery", output.getvalue())
        self.assertNotIn("fixture", output.getvalue())
        self.assertIsNone(self.ctx.n66_new_data)
        self.ctx.installation.save_layout.assert_called_once()
        with self.assertRaises(log.Die):
            Finish().apply(self.ctx)
        self.rd.copy_tree.assert_called_once()

    def test_finish_repairs_store_permissions_only(self):
        self.legacy()
        self.old.chmod(0o777)
        (self.old / "App").chmod(0o750)
        Finish().apply(self.ctx)
        self.assertEqual(self.store.stat().st_mode & 0o777, 0o755)
        self.assertEqual((self.store / "App").stat().st_mode & 0o777, 0o750)
        self.store.chmod(0o750)
        Finish().apply(self.ctx)
        self.assertEqual(self.store.stat().st_mode & 0o777, 0o750)
        self.assertEqual(sum("chmod go-w" in cmd for cmd in self.rd.commands), 1)
        self.rd.copy_tree.assert_not_called()

    def test_failed_permission_change_stops_before_data(self):
        self.legacy()
        self.old.chmod(0o777)
        run = self.rd.sh
        self.rd.sh = lambda cmd, **kw: run(cmd.replace("chmod go-w", "true"), **kw)
        with self.assertRaises(log.Die):
            Finish().apply(self.ctx)
        self.ctx.installation.mount_data.assert_not_called()
        self.rd.sh = run
        Finish().apply(self.ctx)
        self.assertEqual(self.store.stat().st_mode & 0o777, 0o755)

    def test_mount_hides_legacy_but_not_repaired_links(self):
        self.legacy()
        fallback = self.system / cry.CACHE / cry.MAIN
        self.assertTrue(fallback.is_file())
        preboot = self.old.parent
        preboot.rename(self.root / "hidden")
        preboot.mkdir()
        self.assertFalse(fallback.exists())
        preboot.rmdir()
        (self.root / "hidden").rename(preboot)
        Finish().apply(self.ctx)
        self.assertFalse(self.old.exists())
        preboot.rename(self.root / "hidden")
        preboot.mkdir()
        self.check_links()
        Finish().apply(self.ctx)
        self.assertEqual(sum(" && mv " in s for s in self.rd.commands), 1)
        self.assertEqual((self.data / ".refract-slot").read_bytes(), b"16-1\n")
        self.rd.copy_tree.assert_not_called()

    def test_retry_between_rename_and_link_update(self):
        self.legacy()
        self.old.rename(self.store)
        Finish().apply(self.ctx)
        self.check_links()

    def test_resume_upgrades_legacy_checkpoint_only_after_success(self):
        from core.flow import Flow
        self.legacy()
        marker = self.root / ".checkpoints/rootfs.finish"
        old = ("system-cryptexes-2-jetsam-2:" + hashlib.sha256(b"kernel").hexdigest()).encode()
        put(marker, old)
        flow = Flow.__new__(Flow)
        flow.ctx, flow.sel = self.ctx, {"rootfs": [Finish()]}
        self.ctx.dry_run = False
        self.ctx.patch_plan = flow.sel
        before_system_write(self.ctx)
        actual = self.root / "kc.lzss"
        actual.write_bytes(b"wrong")
        with self.assertRaises(log.Die):
            flow._run_patches(["finalize"])
        self.assertEqual(marker.read_bytes(), old)
        self.assertTrue(self.old.exists())
        actual.write_bytes(b"kernel")
        self.bag.unlink()
        with self.assertRaises(log.Die):
            flow._run_patches(["finalize"])
        self.assertEqual(marker.read_bytes(), old)
        put(self.bag, b"fixture")
        flow._run_patches(["finalize"])
        self.check_links()
        self.assertEqual(marker.read_text(), flow.sel["rootfs"][0].checkpoint_version)
        self.bag.unlink()
        with self.assertRaises(log.Die):
            flow._run_patches(["finalize"])
        put(self.bag, b"fixture")
        flow._run_patches(["finalize"])
        self.rd.sync.assert_called_once()
        self.rd.copy_tree.assert_not_called()

    def test_kc_checkpoint_tracks_content_and_failed_write_is_retryable(self):
        from core.flow import Flow
        from patches.device.n66.ios16.rootfs.kernelcache import DEST, Kernelcache
        self.legacy()
        flow = Flow.__new__(Flow)
        flow.ctx, flow.sel = self.ctx, {"rootfs": [Kernelcache(), Finish()]}
        local = self.root / "kc.lzss"
        remote = self.system / DEST.lstrip("/")
        marker = self.root / ".checkpoints/rootfs.n66_kernelcache"
        previous = self.root / ".checkpoints/rootfs.kernelcache"
        put(previous, b"")
        self.ctx.dry_run = True
        self.ctx.final_kernel = Mock(return_value=local)
        roles = ["overlay", "finalize"]
        flow._run_patches(roles)
        self.ctx.final_kernel.assert_not_called()
        self.ctx.dry_run = False
        self.ctx.patch_plan = flow.sel
        before_system_write(self.ctx)
        flow._run_patches(roles)
        self.ctx.final_kernel.assert_called_once()
        self.assertEqual(previous.read_bytes(), b"")
        old = hashlib.sha256(b"kernel").hexdigest()
        self.assertEqual(marker.read_text(), old)
        flow._run_patches(roles)
        self.assertEqual(sum(".refract-kc-" in c and "mv -f" in c for c in self.rd.commands), 1)
        self.rd.sync.assert_called_once()

        # 等待构建之后才会拿到新内容，不能先按工作目录里的旧文件断点跳过。
        def built():
            local.write_bytes(b"new-kc")
            return local

        self.ctx.final_kernel.side_effect = built
        deploy = self.rd.deploy_path
        self.rd.deploy_path = lambda src, dst: put(self.root / dst[1:], b"partial")
        with self.assertRaises(log.Die):
            flow._run_patches(roles)
        self.assertEqual(marker.read_text(), old)
        self.assertEqual(remote.read_bytes(), b"kernel")
        self.assertEqual(list(remote.parent.iterdir()), [remote])
        self.rd.deploy_path = deploy
        flow._run_patches(roles)
        self.assertEqual(marker.read_text(), hashlib.sha256(b"new-kc").hexdigest())
        self.assertEqual(remote.read_bytes(), b"new-kc")
        self.assertEqual(self.rd.sync.call_count, 2)
        self.rd.copy_tree.assert_not_called()

    def test_panic_summary_is_limited_to_target_slot_and_build(self):
        from patches.device.s8000.ios16.impl.rootfs.independent import report_panic
        self.legacy()
        self.ctx.slot = {"id": "16-1", "data": 9}
        self.rd.mounts += b"/dev/disk0s1s9 on /mnt3 (apfs, local)\n"
        directory = self.data / "mobile/Library/Logs/CrashReporter"
        header = {"os_version": "iPhone OS 16.7.16 (20H392)", "incident_id": "private-id"}
        body = {"panicString": 'panic(cpu 0): test "driver"\nprivate-stack' + "X" * 18000}
        name = "panic-full-2026-12-17-062000.ips"
        put(directory / name, (json.dumps(header) + "\n" + json.dumps(body)).encode())
        put(directory / "panic-base-2026-12-17-062000.ips", b"base")
        (directory / "panic-full-2026-12-18-062000.ips").symlink_to(name)
        with redirect_stderr(io.StringIO()) as output:
            Finish().apply(self.ctx)
        self.assertIn(name + ' panic(cpu 0): test "driver"', output.getvalue())
        self.assertNotIn("private", output.getvalue())
        header["os_version"] = "iPhone OS 15.8.8 (19H422)"
        put(directory / name, (json.dumps(header) + "\n" + json.dumps(body)).encode())
        with redirect_stderr(io.StringIO()) as output:
            report_panic(self.ctx)
        self.assertNotIn("test", output.getvalue())
        self.ctx.slot["id"] = "16-2"
        self.rd.commands.clear()
        report_panic(self.ctx)
        self.assertFalse(any("CrashReporter" in c for c in self.rd.commands))

    def test_jetsam_keeps_device_limits_and_uses_16_priorities(self):
        self.legacy()
        self.ctx.donor_dir = self.root / "mnt1"
        Finish().apply(self.ctx)
        table = plistlib.loads(self.jetsam.read_bytes())["Version4"]
        self.assertEqual(table["PListDevice"]["MemoryCapacity"], "2048")
        self.assertEqual(table["System"]["Override"]["Global"]["DarkBootSystemUIHardLimit"], 90)
        self.assertEqual(table["Daemon"], plistlib.loads(self.ctx.n66_jetsam_base)["Version4"]["Daemon"])
        for _, _, name, key in WEB_CONTENT_LIMITS:
            entry = table["XPCService"]["Override"][name]
            self.assertEqual((entry[key], entry["JetsamPriority"]), (1024, 180))
        Finish().apply(self.ctx)
        self.assertEqual(sum("mv -f " in c for c in self.rd.commands), 1)
        self.assertFalse(any("/mnt1/" in c for c in self.rd.commands))
        self.assertEqual((self.ctx.donor_dir / JETSAM.format("N66")).read_bytes(), self.native)

    def test_jetsam_upgrades_previous_output_and_preserves_customizations(self):
        from patches.device.s8000.ios16.rootfs.jetsam import Jetsam
        self.legacy()
        old = compose_jetsam(self.native, self.ctx.n66_jetsam_base, legacy=True)
        new = compose_jetsam(self.native, self.ctx.n66_jetsam_base)
        self.assertNotEqual(old, new)
        self.jetsam.write_bytes(old)
        Jetsam().apply(self.ctx)
        self.assertEqual(self.jetsam.read_bytes(), new)
        table = plistlib.loads(old)
        table["Version4"]["Daemon"]["Custom"] = True
        custom = plistlib.dumps(table, fmt=plistlib.FMT_BINARY)
        self.jetsam.write_bytes(custom)
        with self.assertRaises(log.Die):
            Jetsam().apply(self.ctx)
        self.assertEqual(self.jetsam.read_bytes(), custom)

    def test_jetsam_unknown_table_preserved(self):
        self.legacy()
        self.jetsam.write_bytes(b"custom")
        with self.assertRaises(log.Die):
            Finish().apply(self.ctx)
        self.assertEqual(self.jetsam.read_bytes(), b"custom")
        self.ctx.installation.mount_data.assert_not_called()

    def test_jetsam_interrupted_transfer_preserves_original(self):
        self.legacy()
        run = self.rd.sh

        def partial(command, data=None, **kwargs):
            return run(command, data=data[:10] if data else None, **kwargs)

        self.rd.sh = partial
        with self.assertRaises(log.Die):
            Finish().apply(self.ctx)
        self.assertEqual(self.jetsam.read_bytes(), self.native)
        self.assertEqual(list(self.jetsam.parent.iterdir()), [self.jetsam])
        self.rd.sh = run
        Finish().apply(self.ctx)
        self.assertNotEqual(self.jetsam.read_bytes(), self.native)

    def test_missing_cache_link_is_recreated(self):
        self.legacy()
        (self.system / cry.CACHE).unlink()
        Finish().apply(self.ctx)
        self.check_links()

    def test_refuses_nested_or_wrong_volume(self):
        self.legacy()
        for mounts in (b"/dev/disk0s1s1 on /mnt6 (apfs)\n",
                       b"/dev/disk0s1s8 on /mnt6 (apfs, read-only)\n",
                       self.rd.mounts + b"/dev/disk0s1s6 on /mnt6/private/preboot (apfs)\n", b""):
            self.rd.mounts = mounts
            with self.assertRaises(log.Die):
                Finish().apply(self.ctx)
            self.assertTrue(self.old.exists())
        self.ctx.installation.mount_data.assert_not_called()

    def test_bad_subcache_size_or_uuid_stops_before_move(self):
        self.legacy()
        file = self.old / "OS" / cry.CACHE / (cry.MAIN + ".02.dylddata")
        raw = file.read_bytes()
        for bad in (raw[:-1], raw[:88] + b"X" + raw[89:]):
            file.write_bytes(bad)
            with self.assertRaises(log.Die):
                Finish().apply(self.ctx)
            self.assertTrue(self.old.exists())
        self.ctx.installation.mount_data.assert_not_called()

    def test_unknown_link_or_directory_is_preserved(self):
        self.legacy()
        name = self.system / cry.CACHE
        name.unlink()
        for target in ("somewhere-else", "absent", cry.LINKS[cry.CACHE][0] + " "):
            name.symlink_to(target)
            with self.assertRaises(log.Die):
                Finish().apply(self.ctx)
            self.assertEqual(str(name.readlink()), target)
            name.unlink()
        name.mkdir()
        with self.assertRaises(log.Die):
            Finish().apply(self.ctx)
        self.assertTrue(name.is_dir())
        self.assertTrue(self.old.exists())

    def test_separate_preboot_not_used_as_source(self):
        self.legacy()
        self.old.rename(self.root / "other-volume")
        with self.assertRaises(log.Die):
            Finish().apply(self.ctx)
        self.ctx.installation.mount.assert_not_called()
        self.ctx.installation.mount_data.assert_not_called()

    def test_wrong_launchd_stops_migration(self):
        self.legacy()
        put(self.system / "sbin/launchd", b"wrong", executable=True)
        with self.assertRaises(log.Die):
            Finish().apply(self.ctx)
        self.assertTrue(self.old.exists())

    def test_refuse_unknown_siblings_before_migration(self):
        self.legacy()
        put(self.old / "other", b"do not move")
        with self.assertRaises(RuntimeError):
            Finish().apply(self.ctx)
        self.assertEqual((self.old / "other").read_bytes(), b"do not move")
        self.assertFalse(self.store.exists())

    def test_intermediate_link_cannot_hide_cache(self):
        self.legacy()
        path = self.old / "OS/System"
        path.rename(self.root / "unrelated")
        path.symlink_to(self.root / "unrelated")
        with self.assertRaises(RuntimeError):
            Finish().apply(self.ctx)
        self.assertFalse(self.store.exists())

    def test_refuse_reserved_target_even_with_same_mount_name(self):
        self.ctx.t["mounts"]["system_b"] = 6
        self.rd.mounts = b"/dev/disk0s1s6 on /mnt6 (apfs)\n"
        with self.assertRaises(log.Die):
            BaseStream().apply(self.ctx)
        self.assertFalse(self.system.exists())
