"""系统记录的纯逻辑：编号与分区号分配、分区规则、配置、记账、迁移、识别核对。不需要设备。"""
import os
import tempfile
import unittest
from unittest import mock

os.environ["REFRACT_DEVICE"] = "n56"   # 用例按 N56 的版本、分区与白名单写；core 模块导入时就绑定设备，必须在导入前固定，不跟 state/device 走

from core import slots

CONFIG = {"features": ["core"], "jailbreak_mode": None, "data_protection": "encrypted", "bootargs": ""}


def with_system(state=None, version="15", system=4, data=5, config=CONFIG):
    return slots.new_system(state or slots.default_state(), version, system, data, dict(config))


class AllocationTests(unittest.TestCase):
    def test_ids_take_lowest_free_number_per_version(self):
        state, a = with_system()
        state, b = with_system(state, system=6, data=7)
        state, c = with_system(state, version="14", system=8, data=9)
        self.assertEqual((a, b, c), ("15-1", "15-2", "14-1"))
        state = slots.remove_system(state, "15-1")
        _, again = with_system(state, system=4, data=5)
        self.assertEqual(again, "15-1")

    def test_free_slices_reuse_holes_left_on_device(self):
        identified = {"1": {}, "2": {}, "3": {}}
        self.assertEqual(slots.free_slices(slots.default_state(), identified, 2), [4, 5])
        state, _ = with_system(system=4, data=5)
        self.assertEqual(slots.free_slices(state, identified, 2), [6, 7])
        # 设备上还留着 s6，s4/s5 删掉后又空出来
        state = slots.remove_system(state, "15-1")
        self.assertEqual(slots.free_slices(state, {**identified, "6": {}}, 2), [4, 5])

    def test_reserved_and_taken_slices_are_refused(self):
        with self.assertRaises(slots.SlotError):
            with_system(system=4, data=3)
        with self.assertRaises(slots.SlotError):
            with_system(system=2, data=5)
        with self.assertRaises(slots.SlotError):
            with_system(system=5, data=1)
        with self.assertRaises(slots.SlotError):
            with_system(system=4, data=4)
        state, _ = with_system()
        with self.assertRaises(slots.SlotError):
            with_system(state, system=6, data=5)

    def test_overwrite_pair_takes_s1_s2_together_only(self):
        state, sid = with_system(system=1, data=2)
        self.assertEqual((state["systems"][sid]["system"], state["systems"][sid]["data"]), (1, 2))
        with self.assertRaises(slots.SlotError):
            with_system(system=4, data=2)

    def test_system_may_take_s1(self):
        state, sid = with_system(system=1, data=4)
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

    def test_pending_boot_cannot_confirm_a_later_driver_selection(self):
        state, sid = with_system()
        before = state["systems"][sid]
        state = slots.set_config(state, sid, {"features": ["core", "pmu", "charging"]})
        after = state["systems"][sid]
        old = slots.record_boot(state, sid, "old", built_for=before)
        self.assertTrue(old["systems"][sid]["boot"]["stale"])
        self.assertEqual(old["systems"][sid]["config"], after["config"])
        current = slots.record_boot(old, sid, "new", built_for=after)
        self.assertFalse(current["systems"][sid]["boot"]["stale"])

    def test_install_and_format_bookkeeping(self):
        state, sid = with_system()
        state = slots.record_installed(state, sid)
        self.assertEqual(slots.content_of(state, 4), "15-1 Sys")
        self.assertEqual(slots.content_of(state, 5), "15-1 Data")
        state = slots.record_boot(state, sid, "abc")
        state = slots.mark_formatted(state, 5)
        self.assertFalse(state["systems"][sid]["installed"])
        self.assertIsNone(state["systems"][sid]["boot"])

    def test_remove_clears_content_but_s1_stays_known_empty(self):
        state, sid = with_system(system=1, data=4)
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
    def test_baseband_never_formatted(self):
        with self.assertRaises(slots.SlotError):
            slots.check_format(slots.default_state(), 3, donor_ready=True)

    def test_overwriting_native_12_system_needs_donor(self):
        with self.assertRaises(slots.SlotError):
            slots.check_format(slots.default_state(), 1, donor_ready=False)
        self.assertTrue(slots.check_format(slots.default_state(), 1, donor_ready=True))
        self.assertTrue(slots.check_format(slots.default_state(), 2, donor_ready=False))

    def test_slice_table_shows_owner(self):
        state, sid = with_system()
        rows = {r["slice"]: r for r in slots.slice_table(state, {"1": {}, "2": {}, "3": {}, "4": {}, "5": {}})}
        self.assertEqual(rows[4]["belongs"], "15-1 Sys")
        self.assertEqual(rows[3]["belongs"], "baseband")
        self.assertFalse(rows[3]["protection"]["format"])


class PairStatusTests(unittest.TestCase):
    def installed(self):
        state, sid = with_system(version="13")
        return slots.record_installed(state, sid), sid

    def identity(self, marker="13-1"):
        return {4: {"kind": "System", "build": "17H35", "encrypted": False, "marker": None},
                5: {"kind": "Data", "build": None, "encrypted": True, "marker": marker}}

    def test_matching_pair_is_ok(self):
        state, sid = self.installed()
        self.assertEqual(slots.pair_status(state, sid, self.identity())[0], "ok")

    def test_encrypted_unmounted_data_is_unknown(self):
        state, sid = self.installed()
        identity = self.identity()
        identity[5] = {"kind": None, "build": None, "encrypted": True, "marker": None}
        self.assertEqual(slots.pair_status(state, sid, identity)[0], "unknown")

    def test_wrong_build_or_marker_is_mismatch(self):
        state, sid = self.installed()
        identity = self.identity()
        identity[4]["build"] = "16H88"
        self.assertEqual(slots.pair_status(state, sid, identity)[0], "mismatch")
        self.assertEqual(slots.pair_status(state, sid, self.identity("13-2"))[0], "mismatch")

    def test_gui_rejects_installation_evidence_from_previous_usb_connection(self):
        from gui import systems_payload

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
        updated = slots.record_identification(state, {"1": {}, "2": {}, "3": {}}, ["new"])
        self.assertFalse(updated["systems"][sid]["installed"])
        self.assertIsNone(updated["systems"][sid]["boot"])
        self.assertEqual(updated["systems"][sid]["config"], state["systems"][sid]["config"])
        self.assertEqual(updated["content"], slots.ORIGINAL_CONTENT)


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
        record = state["systems"]["14-1"]
        self.assertEqual((record["system"], record["data"]), (4, 5))
        self.assertEqual(record["names"], {"system": "System14", "data": "Data14"})
        self.assertEqual(record["config"]["data_protection"], "none")
        self.assertEqual(record["boot"]["inputs_sha"], "abc")
        self.assertEqual(state["content"]["4"], "14-1 Sys")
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

    def test_mutate_does_not_save_when_rule_refuses(self):
        path = os.path.join(tempfile.mkdtemp(), "volumes.json")
        with self.assertRaises(slots.SlotError):
            slots.mutate(path, lambda st: with_system(st, system=3, data=5)[0])
        self.assertFalse(os.path.exists(path))


if __name__ == "__main__":
    unittest.main()
