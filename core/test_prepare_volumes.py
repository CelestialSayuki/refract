"""写盘前的卷准备：只认卷类型，不同类型的 System 分区换法不同，被保护的卷一个都不动。"""
import contextlib
import struct
import unittest
from types import SimpleNamespace
from unittest import mock

from core import flow, log, slots, slots_cli, slots_device
from core.apfs import NAME_OFF, ROLE_OFF
from patches.lib.keys import keep_data


def block(name, role):
    sb = bytearray(0x1000)
    sb[NAME_OFF:NAME_OFF + len(name)] = name.encode()
    struct.pack_into("<H", sb, ROLE_OFF, role)
    return sb


class Prepare(unittest.TestCase):
    def run_with(self, volumes, system, data, state=None, keep=False, refuse=False, preboot=False):
        """volumes：{分区号: (名字, role, 加密)}。返回 (操作顺序, 结束时的卷)。"""
        disk, done = dict(volumes), []

        class Apfs:
            def __init__(self, ctx): pass
            def volumes(self): return [(n, 0, block(v[0], v[1])) for n, v in sorted(disk.items())]
            def enc_state(self, sb):
                name = bytes(sb[NAME_OFF:NAME_OFF + 64]).split(b"\0")[0].decode()
                return "encrypted" if next(v for v in disk.values() if v[0] == name)[2] else "UNENCRYPTED"
            def update_superblocks(self, changes, write=False):
                for n, c in changes.items():
                    disk[n] = (c.get("name", disk[n][0]), c.get("role", disk[n][1]), disk[n][2])
            def append_volume(self, name, encrypted=False, index=None):
                done.append(("new", index)); disk[index] = (name, 0, encrypted)

        def delete(ctx, rd, n):
            done.append(("delete", n)); del disk[n]
        slot = {"id": "15-1", "system": system, "data": data, "version": "15", "names": {"system": "iOS 15", "data": "iOS 15 Data"}}
        ctx = SimpleNamespace(slot=slot, t={"data_protection": "encrypted", "volumes": {"preboot": preboot}}, hook=lambda *a: None, keep_data=keep,
                              data_mount="/mnt7")
        fake = SimpleNamespace(ctx=ctx, rd=SimpleNamespace(require_sep=lambda: None), sel={})
        with contextlib.ExitStack() as stack:
            for target in (flow, slots_device):
                stack.enter_context(mock.patch.object(target, "Apfs", Apfs))
            stack.enter_context(mock.patch.object(slots_device, "delete_slice", delete))
            unlock = mock.Mock(side_effect=log.Die("写不进去") if refuse else None)
            for name, value in {"unlock": unlock, "clean": lambda ctx: done.append("clean")}.items():
                stack.enter_context(mock.patch.object(keep_data, name, value))
            ctx.installation = mock.Mock()
            ctx.ssh = SimpleNamespace(sh=lambda *a, **k: b"yes")
            store = {"state": state or slots.default_state()}
            stack.enter_context(mock.patch.object(slots, "mutate", lambda path, fn: store.update(state=fn(store["state"]))))
            stack.enter_context(mock.patch.object(slots_cli, "_state", lambda: store["state"]))
            removed = stack.enter_context(mock.patch.object(flow.shutil, "rmtree"))
            try:
                flow.Flow._slot_prepare_volumes(fake)
            except log.Die:
                done.append("refused")
            self.state, self.removed = store["state"], [call.args[0] for call in removed.call_args_list]
        return done, disk

    NATIVE = {1: ("System", 1, False), 2: ("Data", 2, True), 3: ("Baseband Data", 0x80, False)}

    def check(self, system, data):
        done, disk = self.run_with({**self.NATIVE, 6: ("Old", 0x40, True)}, system, data)
        self.assertNotIn("refused", done)
        self.assertEqual((disk[system][0], disk[system][2]), ("iOS 15", False))
        self.assertEqual((disk[data][0], disk[data][2]), ("iOS 15 Data", True))
        self.assertEqual(disk[3], self.NATIVE[3])
        for n in {1, 2} - {system, data}:
            self.assertEqual(disk[n], self.NATIVE[n])

    def test_any_system_or_data_volume_may_be_replaced(self):
        for pair in ((1, 2), (4, 5), (2, 1), (1, 6), (6, 2), (6, 7), (7, 6)):
            with self.subTest(pair):
                self.check(*pair)

    def test_replacing_a_system_keeps_it_until_the_wipe(self):
        state = slots.default_state()
        state, old = slots.new_system(state, "14", 6, 7, slots.default_config("14"))
        state = slots.record_installed(state, old)
        with self.assertRaises(slots.SlotError):
            slots.new_system(state, "15", 6, 7, slots.default_config("15"))
        state, new = slots.new_system(state, "15", 6, 7, slots.default_config("15"), replaces=old)
        self.assertEqual(slots.slice_owners(state)[6], (old, "Sys"))
        self.assertEqual(slots.slices_on_device(state, new), [])
        self.assertEqual(list(slots.remove_system(state, new)["systems"]), [old])
        # 旧 Data 识别不出类型（锁着）也要能覆盖：按记录里的卷名认
        done, disk = self.run_with({**self.NATIVE, 6: ("iOS 14", 0, False), 7: ("iOS 14 - Data", 0, True)}, 6, 7,
                                   {**state, "systems": {old: state["systems"][old], "15-1": state["systems"][new]}})
        self.assertNotIn("refused", done)
        self.assertEqual((disk[6][0], disk[7][0]), ("iOS 15", "iOS 15 Data"))
        self.assertEqual(list(self.state["systems"]), ["15-1"])
        self.assertTrue(self.removed and all(path.endswith(f"build/systems/{old}") for path in self.removed))

    def test_keeping_data_only_replaces_system(self):
        state = slots.default_state()
        state, old = slots.new_system(state, "14", 6, 7, slots.default_config("14"))
        state = slots.record_installed(state, old)
        state, new = slots.new_system(state, "15", 6, 7, slots.default_config("15"), replaces=old)
        state = {**state, "systems": {old: state["systems"][old], "15-1": state["systems"][new]}}
        volumes = {**self.NATIVE, 6: ("iOS 14", 0, False), 7: ("iOS 14 - Data", 0, True)}
        done, disk = self.run_with(volumes, 6, 7, state, keep=True)
        self.assertEqual(done, [("delete", 6), ("new", 6), "clean"])
        self.assertEqual((disk[6][0], disk[7][0]), ("iOS 15", "iOS 15 Data"))
        self.assertTrue(slots.keeps_data(self.state["systems"]["15-1"]))
        self.assertEqual(slots.content_of(self.state, 7), "15-1 Data")          # 中途断了，下次还认得
        # 写不进旧 Data，或 Data 来历不明、来自 macOS：什么都不动
        self.assertEqual(self.run_with(volumes, 6, 7, state, keep=True, refuse=True), (["refused"], volumes))
        for content in (None, "macos12 Data"):
            odd = {**state, "content": {**state["content"], "7": content}}
            self.assertEqual(self.run_with(volumes, 6, 7, odd, keep=True), (["refused"], volumes))
        # 不保留：照旧重建，也不留下“要保留”的记号
        self.run_with(volumes, 6, 7, state)
        self.assertFalse(slots.keeps_data(self.state["systems"]["15-1"]))

    def test_rewriting_system_never_forgets_user_data(self):
        state, sid = slots.new_system(slots.default_state(), "13", 6, 7, slots.default_config("13"))
        self.assertFalse(slots.keeps_data(slots.mark_not_installed(state, sid)["systems"][sid]))
        state = slots.mark_not_installed(slots.record_installed(state, sid), sid)
        self.assertTrue(slots.keeps_data(state["systems"][sid]))

    def test_system_gets_its_own_preboot_unless_one_exists(self):
        state, sid = slots.new_system(slots.default_state(), "15", 1, 2, slots.default_config("15"))
        state = {**state, "systems": {"15-1": state["systems"][sid]}}
        name = "iOS 15 - Preboot"
        done, disk = self.run_with(self.NATIVE, 1, 2, state, preboot=True)
        self.assertEqual((disk[4], self.state["systems"]["15-1"]["preboot"]), ((name, 0x10, False), 4))
        self.assertEqual(slots.slice_owners(self.state)[4], ("15-1", "Preboot"))
        # 重装：删掉自己的再建；删系统时一并删，不归它的 Preboot 不能删
        again, disk = self.run_with(disk, 1, 2, self.state, preboot=True)
        self.assertLess(again.index(("delete", 4)), again.index(("delete", 2)))
        self.assertEqual((disk[4], self.state["systems"]["15-1"]["preboot"]), ((name, 0x10, False), 4))
        self.assertIn(4, slots.slices_on_device(slots.record_installed(self.state, "15-1"), "15-1"))
        # 容器里已有别的 Preboot：不建，也不碰它
        volumes = {**self.NATIVE, 4: ("Preboot", 0x10, False)}
        done, disk = self.run_with(volumes, 1, 2, state, preboot=True)
        self.assertEqual(disk[4], volumes[4])
        self.assertNotIn("preboot", self.state["systems"]["15-1"])
        self.assertEqual([n for n, v in disk.items() if v[1] == 0x10], [4])

    def test_vm_volume_is_emptied(self):
        done, disk = self.run_with({**self.NATIVE, 6: ("VM", 0x8, False)}, 1, 2)
        self.assertEqual([step for step in done if step[1] == 6], [("delete", 6), ("new", 6)])
        self.assertEqual(disk[6], ("VM", 0x8, False))

    def test_other_volumes_are_never_touched(self):
        volumes = {**self.NATIVE, 4: ("Preboot", 0x10, False), 5: ("mystery", 0, False)}
        for bad in (3, 4, 5):
            for pair in ((bad, 7), (7, bad)):
                with self.subTest(pair):
                    done, disk = self.run_with(volumes, *pair)
                    self.assertEqual(done, ["refused"])
                    self.assertEqual(disk, volumes)


if __name__ == "__main__":
    unittest.main()
