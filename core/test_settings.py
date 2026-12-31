"""系统记录的开关覆盖（slots set --setting / slots settings）：解析与校验、记录合并与过期标记、
合到目标清单、断点与 TrustCache 指纹带上开关。不需要设备。
core.slots 依赖 fcntl、core.flow 与大部分 impl 依赖 libc（decmpfs），只能在 Mac/Linux 上导入：导入失败的用例跳过。"""
import importlib
import json
import os
import unittest
from unittest import mock
from types import SimpleNamespace

os.environ.setdefault("REFRACT_DEVICE", "j81")

from core import patch as patchmod
from core import target


def _try_import(name):
    try:
        return importlib.import_module(name), None
    except (ImportError, OSError, TypeError) as exc:     # Windows：没有 fcntl、ctypes 找不到 libc
        return None, exc


slots, SLOTS_ERROR = _try_import("core.slots")
slots_cli, CLI_ERROR = _try_import("core.slots_cli")
flow, FLOW_ERROR = _try_import("core.flow")

CONFIG = {"features": ["macos"], "jailbreak_mode": None, "data_protection": "encrypted", "bootargs": ""}
TABLE = {"ssh_usb_only": (True, ["rootfs.ssh_access"]), "some_flag": (True, ["x"]),
         "some_level": (3, ["x"]), "some_name": ("a", ["x"])}


class FakePatch(patchmod.Patch):
    """不注册（没有 id）。"""
    settings = {"b_flag": True, "a_flag": False}


class TargetSettingsTests(unittest.TestCase):
    def test_apply_settings_overrides_port_values_and_records_them(self):
        t = {"ssh_usb_only": True, "other": 1}
        overrides = target.apply_settings(t, {"ssh_usb_only": False})
        self.assertEqual(overrides, {"ssh_usb_only": False})
        self.assertIs(t["ssh_usb_only"], False)
        self.assertEqual(t["other"], 1)
        self.assertEqual(t["setting_overrides"], {"ssh_usb_only": False})
        target.apply_settings(t, None)
        self.assertEqual(t["setting_overrides"], {})

    def test_setting_values_use_target_then_declared_default(self):
        values = patchmod.setting_values(FakePatch(), {"a_flag": True})
        self.assertEqual(list(values), ["a_flag", "b_flag"])           # 排好序，指纹稳定
        self.assertEqual(values, {"a_flag": True, "b_flag": True})


@unittest.skipIf(CLI_ERROR is not None, f"本机无法导入 core.slots_cli：{CLI_ERROR}")
class ParseTests(unittest.TestCase):
    def test_settings_system_named_like_version(self):
        args = SimpleNamespace(id="macos12", json=True)
        record = {"version": args.id, "config": {"settings": {"ssh_usb_only": True}}}
        table = {"ssh_usb_only": (False, ["rootfs.ssh_access"])}
        for systems in ({}, {args.id: record}):
            with self.subTest(systems=systems), mock.patch.dict(slots.VERSION_TARGETS, {"macos12": "j86-macos12"}), \
                    mock.patch.object(slots_cli, "_state", return_value={"systems": systems}), \
                    mock.patch.object(slots_cli, "setting_table", return_value=table), mock.patch("builtins.print") as output:
                slots_cli.cmd_settings(args)
                result = json.loads(output.call_args.args[0])
                self.assertEqual(result["system"], args.id if systems else None)
                self.assertIs(result["settings"]["ssh_usb_only"]["value"], bool(systems))

    def test_values(self):
        parse = slots_cli.parse_setting_value
        self.assertIs(parse("true"), True)
        self.assertIs(parse("OFF"), False)
        self.assertEqual(parse("12"), 12)
        self.assertEqual(parse("1.5"), 1.5)
        self.assertEqual(parse("abc"), "abc")
        self.assertIsNone(parse(""))

    def test_changes_are_validated_against_declared_keys(self):
        parse = slots_cli.parse_setting_changes
        self.assertEqual(parse(["ssh_usb_only=false", "some_flag="], TABLE),
                         {"ssh_usb_only": False, "some_flag": None})
        self.assertEqual(parse(["some_level=5", "some_name=b"], TABLE), {"some_level": 5, "some_name": "b"})
        for bad in (["ssh_usb_onyl=false"], ["ssh_usb_only=flase"], ["ssh_usb_only"], ["=1"],
                    ["some_level=yes"], ["some_level=abc"]):
            with self.assertRaises(slots.SlotError, msg=bad):
                parse(bad, TABLE)


@unittest.skipIf(SLOTS_ERROR is not None, f"本机无法导入 core.slots：{SLOTS_ERROR}")
class RecordTests(unittest.TestCase):
    def setUp(self):
        # core.slots 导入时按当时的 REFRACT_DEVICE 绑定版本表；和别的用例（n56）同跑时先导入的会赢，这里固定成 j81 的
        from core import target
        patcher = mock.patch.dict(slots.VERSION_TARGETS, target.versions("j81"))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.state, self.sid = slots.new_system(slots.default_state(), "macos12", 6, 7, dict(CONFIG))

    def test_merge_remove_and_noop(self):
        state = slots.set_settings(self.state, self.sid, {"ssh_usb_only": False, "other_flag": True})
        self.assertEqual(state["systems"][self.sid]["config"]["settings"],
                         {"ssh_usb_only": False, "other_flag": True})
        same = slots.set_settings(state, self.sid, {"ssh_usb_only": False})
        self.assertIs(same, state)
        state = slots.set_settings(state, self.sid, {"ssh_usb_only": None, "other_flag": None})
        self.assertNotIn("settings", state["systems"][self.sid]["config"])

    def test_change_marks_boot_stale_and_installed_system_pending(self):
        state = slots.record_boot(slots.record_installed(self.state, self.sid), self.sid, "abc")
        state = slots.set_settings(state, self.sid, {"ssh_usb_only": False})
        record = state["systems"][self.sid]
        self.assertTrue(record["boot"]["stale"])
        self.assertTrue(record["settings_pending_rootfs"])
        state = slots.clear_settings_pending(state, self.sid)
        self.assertNotIn("settings_pending_rootfs", state["systems"][self.sid])

    def test_planned_system_is_not_pending(self):
        state = slots.set_settings(self.state, self.sid, {"ssh_usb_only": False})
        self.assertNotIn("settings_pending_rootfs", state["systems"][self.sid])


@unittest.skipIf(FLOW_ERROR is not None, f"本机无法导入 core.flow：{FLOW_ERROR}")
class FlowFingerprintTests(unittest.TestCase):
    def test_marker_and_tc_inputs_follow_settings(self):
        p = FakePatch()
        plain = SimpleNamespace(checkpoint_version=2, settings={})
        stub = SimpleNamespace(ctx=SimpleNamespace(t={"a_flag": False}), sel={"rootfs": [p, plain]})
        marker = flow.Flow._marker_version(stub, p)
        self.assertEqual(flow.Flow._marker_version(stub, plain), "2")          # 没声明开关的补丁不变
        self.assertEqual(marker, "|settings=" + json.dumps({"a_flag": False, "b_flag": True}, sort_keys=True))
        stub.ctx.t["a_flag"] = True
        self.assertNotEqual(flow.Flow._marker_version(stub, p), marker)
        self.assertEqual(flow.Flow._rootfs_settings(stub), {"a_flag": True, "b_flag": True})


if __name__ == "__main__":
    unittest.main()
