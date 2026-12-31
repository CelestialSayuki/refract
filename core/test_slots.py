"""系统记录的纯逻辑：编号与分区号分配、分区规则、配置、记账、迁移、识别核对。不需要设备。"""
import os
import tempfile
import unittest
from unittest import mock

os.environ["REFRACT_DEVICE"] = "n56"   # 用例按 N56 的版本、分区与白名单写；core 模块导入时就绑定设备，必须在导入前固定，不跟 state/device 走

from core import slots

BASEBAND_VOLUME = {"name": "Baseband Data", "role": 0x80}
CONFIG = {"features": ["core"], "jailbreak_mode": None, "data_protection": "encrypted", "bootargs": ""}


def with_system(state=None, version="15", system=4, data=5, config=CONFIG):
    return slots.new_system(state or slots.default_state(), version, system, data, dict(config))


class AllocationTests(unittest.TestCase):
    def test_ids_take_lowest_free_number_per_version(self):
        state, a = with_system()
        state, b = with_system(state, system=6, data=7)
        state, c = with_system(state, version="14", system=8, data=9)
        self.assertEqual((a, b, c), ("15", "15-2", "14"))
        state = slots.remove_system(state, "15")
        _, again = with_system(state, system=4, data=5)
        self.assertEqual(again, "15")

    def test_free_slices_reuse_holes_left_on_device(self):
        identified = {"1": {}, "2": {}, "3": BASEBAND_VOLUME}
        self.assertEqual(slots.free_slices(slots.default_state(), identified, 2), [4, 5])
        state, _ = with_system(system=4, data=5)
        self.assertEqual(slots.free_slices(state, identified, 2), [6, 7])
        # 设备上还留着 s6，s4/s5 删掉后又空出来
        state = slots.remove_system(state, "15")
        self.assertEqual(slots.free_slices(state, {**identified, "6": {}}, 2), [4, 5])

    def test_only_volume_type_decides_what_may_be_taken(self):
        volumes = {"1": {"name": "System", "role": 1, "kind": "System"}, "2": {"name": "Data", "role": 2, "kind": "Data"},
                   "3": {"name": "Hardware", "role": 0x140}, "4": {"name": "Preboot", "role": 0x10},
                   "5": {"name": "Old", "role": 0x40}, "6": {"name": "x", "role": 0, "kind": "System"},
                   "7": {"name": "?", "role": 0, "kind": None}, "8": BASEBAND_VOLUME}
        state = dict(slots.default_state(), identified=volumes)
        for system, data in ((1, 2), (2, 1), (9, 2), (1, 9), (5, 6), (9, 10)):
            for version in ("13", "14", "15", "16"):
                with_system(state, version=version, system=system, data=data)
        for bad in (3, 4, 7, 8):
            for pair in ((bad, 9), (9, bad)):
                with self.assertRaises(slots.SlotError):
                    with_system(state, system=pair[0], data=pair[1])
        self.assertEqual(slots.reserved_slices(state), (3, 4, 7, 8))
        self.assertEqual(slots.reusable_slices(state), [1, 2, 5, 6])

    def test_taken_slices_are_refused(self):
        with self.assertRaises(slots.SlotError):
            with_system(system=4, data=4)
        state, _ = with_system()
        with self.assertRaises(slots.SlotError):
            with_system(state, system=6, data=5)

    def test_default_placement(self):
        identified = {"1": {}, "2": {}, "3": BASEBAND_VOLUME}
        state = dict(slots.default_state(), identified=identified)
        self.assertEqual(slots.default_slices(state, "13"), (1, 2))
        for version in ("14", "15", "16"):
            self.assertEqual(slots.default_slices(state, version), (4, 5))
            planned, sid = with_system(version=version)
            self.assertEqual(slots.set_slices(planned, sid, 1, 2)["systems"][sid]["data"], 2)

    def test_system_may_take_s1(self):
        state, sid = with_system(version="13", system=1, data=4)
        self.assertEqual(state["systems"][sid]["system"], 1)

    def test_new_system_gets_its_own_volume_names(self):
        state, sid = with_system()
        self.assertEqual(state["systems"][sid]["names"], {"system": "iOS 15", "data": "iOS 15 - Data"})
        state, sid2 = with_system(state, system=6, data=7)
        self.assertEqual(state["systems"][sid2]["names"], {"system": "iOS 15 (2)", "data": "iOS 15 (2) - Data"})

    def test_names_can_be_set_and_are_checked(self):
        state, sid = with_system()
        state = slots.set_name(state, sid, "  我的 iOS  ")
        self.assertEqual(state["systems"][sid]["names"], {"system": "我的 iOS", "data": "我的 iOS - Data"})
        for bad in ("", "a/b", "Data", "x" * 250):
            with self.assertRaises(slots.SlotError):
                slots.set_name(state, sid, bad)
        state2, sid2 = with_system(state, system=6, data=7)
        with self.assertRaises(slots.SlotError):
            slots.set_name(state2, sid2, "我的 iOS")


class ChangeTests(unittest.TestCase):
    def test_slices_change_only_before_install(self):
        state, sid = with_system()
        state = slots.set_slices(state, sid, 6, 7)
        state = slots.record_installed(state, sid)
        with self.assertRaises(slots.SlotError):
            slots.set_slices(state, sid, 4, 5)

    def test_config_change_marks_boot_stale_and_keeps_data_protection_of_installed(self):
        state, sid = with_system()
        state = slots.record_installed(state, sid)
        state = slots.record_boot(state, sid, "abc")
        state = slots.set_config(state, sid, {"features": ["core", "wifi"]})
        self.assertTrue(state["systems"][sid]["boot"]["stale"])
        with self.assertRaises(slots.SlotError):
            slots.set_config(state, sid, {"data_protection": "none"})

    def test_install_and_format_bookkeeping(self):
        state, sid = with_system()
        state = slots.record_installed(state, sid)
        self.assertEqual(slots.content_of(state, 4), "15 Sys")
        self.assertEqual(slots.content_of(state, 5), "15 Data")
        state = slots.record_boot(state, sid, "abc")
        state = slots.mark_formatted(state, 5)
        self.assertFalse(state["systems"][sid]["installed"])
        self.assertIsNone(state["systems"][sid]["boot"])

    def test_remove_clears_content_but_s1_stays_known_empty(self):
        state, sid = with_system(version="13", system=1, data=4)
        state = slots.record_installed(state, sid)
        state = slots.remove_system(state, sid)
        self.assertNotIn(sid, state["systems"])
        self.assertIsNone(slots.content_of(state, 1))
        self.assertNotIn("4", state["content"])

    def test_adopted_system_is_installed_without_boot_record(self):
        names = {"system": "System15", "data": "Data15"}
        state, sid = slots.adopt_system(slots.default_state(), "15", 4, 5, names, dict(CONFIG))
        record = state["systems"][sid]
        self.assertTrue(record["installed"] and record["adopted"] and record["config_unknown"])
        self.assertIsNone(record["boot"])
        self.assertEqual(record["names"], names)


class GateTests(unittest.TestCase):
    def test_overwriting_native_12_system_needs_donor(self):
        with self.assertRaises(slots.SlotError):
            slots.check_format(slots.default_state(), 1, donor_ready=False)
        self.assertTrue(slots.check_format(slots.default_state(), 1, donor_ready=True))
        self.assertTrue(slots.check_format(slots.default_state(), 2, donor_ready=False))


class BasebandLayoutTests(unittest.TestCase):
    """有的设备有单独的基带卷，有的没有：以识别结果为准，没识别过用机型约定。"""

    def test_without_baseband_volume_s3_is_an_ordinary_slice(self):
        state = slots.record_identification(slots.default_state(), {"1": {}, "2": {}}, ["usb"])
        self.assertIsNone(slots.baseband_slice(state))
        self.assertNotIn("3", state["content"])
        self.assertEqual(slots.free_slices(state, state["identified"], 2), [3, 4])
        state, sid = with_system(state, system=3, data=4)
        self.assertEqual(state["systems"][sid]["system"], 3)
        self.assertTrue(slots.protection(state, 3)["format"])

    def test_baseband_volume_is_protected_wherever_it_is(self):
        volumes = {"1": {}, "2": {}, "3": {"name": "iOS 13", "role": 1}, "5": BASEBAND_VOLUME}
        state = slots.record_identification(slots.default_state(), volumes, ["usb"])
        self.assertEqual(slots.reserved_slices(state), (5,))
        self.assertEqual(state["content"]["5"], "baseband")
        with self.assertRaises(slots.SlotError):
            with_system(state, system=6, data=5)


class PairStatusTests(unittest.TestCase):
    def installed(self):
        state, sid = with_system(version="13")
        return slots.record_installed(state, sid), sid

    def identity(self, marker="13"):
        return {4: {"kind": "System", "build": "17H35", "encrypted": False, "marker": None},
                5: {"kind": "Data", "build": None, "encrypted": True, "marker": marker}}

    def test_matching_pair_is_ok(self):
        state, sid = self.installed()
        self.assertEqual(slots.pair_status(state, sid, self.identity())[0], "ok")

    @mock.patch.object(slots, "SINGLE_VOLUME_VERSIONS", {"13"})
    def test_single_volume_leaves_original_data_out_of_install_and_delete(self):
        state, sid = with_system(version="13", system=1, data=2)
        original = slots.content_of(state, 2)
        state = slots.record_installed(state, sid)
        self.assertEqual(slots.content_of(state, 2), original)
        self.assertEqual(slots.slices_on_device(state, sid), [1])
        self.assertEqual(slots.slice_owners(state)[2], (sid, "Data"))  # 仍占号
        self.assertFalse(slots.keeps_data(state["systems"][sid]))
        interrupted = slots.mark_not_installed(state, sid)
        self.assertEqual(slots.content_of(interrupted, 2), original)
        self.assertEqual(slots.content_of(slots.remove_system(state, sid), 2), original)

    @mock.patch.object(slots, "SINGLE_VOLUME_VERSIONS", {"13"})
    def test_single_volume_identification_checks_system_only(self):
        state, sid = self.installed()
        only_system = {4: self.identity()[4]}
        state = slots.record_identification(state, {"4": only_system[4]}, ["usb"])
        self.assertTrue(state["systems"][sid]["installed"])
        self.assertEqual(slots.pair_status(state, sid, only_system)[0], "ok")
        observed = {**only_system, 5: {"kind": "Data", "name": "Data", "encrypted": True}}
        self.assertEqual(slots.pair_status(state, sid, observed)[0], "ok")
        self.assertEqual(slots.pair_status(state, sid, {})[0], "mismatch")
        self.assertEqual(slots.pair_status(state, sid, {4: {"kind": "System", "build": "16H88"}})[0], "mismatch")

    def test_encrypted_unmounted_data_is_unknown(self):
        state, sid = self.installed()
        identity = self.identity()
        identity[5] = {"kind": None, "build": None, "encrypted": True, "marker": None}
        self.assertEqual(slots.pair_status(state, sid, identity)[0], "unknown")

    def test_locked_marker_is_matched_by_volume_name(self):
        state, sid = self.installed()
        identity = self.identity(None)
        identity[5].update(marker_locked=True, name=state["systems"][sid]["names"]["data"])
        self.assertEqual(slots.pair_status(state, sid, identity)[0], "ok")
        del identity[5]["name"]
        self.assertEqual(slots.pair_status(state, sid, identity)[0], "unknown")

    def test_wrong_build_or_marker_is_mismatch(self):
        state, sid = self.installed()
        identity = self.identity()
        identity[4]["build"] = "16H88"
        self.assertEqual(slots.pair_status(state, sid, identity)[0], "mismatch")
        self.assertEqual(slots.pair_status(state, sid, self.identity("13-2"))[0], "mismatch")

    def test_gui_rejects_installation_evidence_from_previous_usb_connection(self):
        from web.systems import systems_payload

        state, sid = self.installed()
        state["identified"] = {str(index): info for index, info in self.identity().items()}
        with mock.patch.object(slots, "load_state", return_value=state), \
                mock.patch("core.device_identity.usb_connection", return_value=["attached"]):
            record = systems_payload()["systems"][sid]
            self.assertEqual(record["install_status"], "unverified")
            state["identified_usb"] = ["attached"]
            record = systems_payload()["systems"][sid]
            self.assertTrue(record["installed"])
        with mock.patch.object(slots, "load_state", return_value=state), \
                mock.patch("core.device_identity.usb_connection", return_value=["reattached"]):
            payload = systems_payload()
            self.assertFalse(payload["systems"][sid]["installed"])
            self.assertEqual(payload["systems"][sid]["install_status"], "unverified")
            self.assertEqual(payload["identified"], {})

    def test_identifying_after_restore_clears_installation_if_volumes_are_gone(self):
        state, sid = self.installed()
        state = slots.record_boot(state, sid, "old")
        updated = slots.record_identification(state, {"1": {}, "2": {}, "3": BASEBAND_VOLUME}, ["new"])
        self.assertFalse(updated["systems"][sid]["installed"])
        self.assertIsNone(updated["systems"][sid]["boot"])
        self.assertEqual(updated["systems"][sid]["config"], state["systems"][sid]["config"])
        self.assertEqual(updated["content"], slots.original_content(updated))


class MigrationTests(unittest.TestCase):
    OLD = {"device_id": "X1",
           "slices": {"1": "12 Sys", "2": "12 Data", "3": "baseband", "4": "14 Sys", "5": "14 Data"},
           "content": {"1": "12 Sys", "2": "12 Data", "3": "baseband", "4": "14 Sys", "5": "14 Data"},
           "released": [6, 7], "installed": {"14": {"system": 4, "data": 5}},
           "boot": {"14": {"inputs_sha": "abc", "confirmed": True, "stale": False}},
           "data_protection": {"14": "none"}}

    def test_old_install_becomes_first_system_of_its_version(self):
        with mock.patch.object(slots, "default_config", return_value=dict(CONFIG)):
            state = slots.migrate(dict(self.OLD))
        record = state["systems"]["14"]
        self.assertEqual((record["system"], record["data"]), (4, 5))
        self.assertEqual(record["names"], {"system": "System14", "data": "Data14"})
        self.assertEqual(record["config"]["data_protection"], "none")
        self.assertEqual(record["boot"]["inputs_sha"], "abc")
        self.assertEqual(state["content"]["4"], "14 Sys")
        for key in ("slices", "released", "installed", "boot", "data_protection"):
            self.assertNotIn(key, state)
        self.assertEqual(state["device_id"], "X1")

    def test_new_format_is_left_alone(self):
        state = slots.default_state()
        self.assertEqual(slots.migrate(state), state)


class PersistenceTests(unittest.TestCase):
    def test_mutate_applies_change_and_persists(self):
        path = os.path.join(tempfile.mkdtemp(), "volumes.json")
        slots.mutate(path, lambda st: {**st, "device_id": "X1"})
        self.assertEqual(slots.load_state(path)["device_id"], "X1")


if __name__ == "__main__":
    unittest.main()
