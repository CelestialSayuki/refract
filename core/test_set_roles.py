"""rootfs.set_roles：只有原机那一对卷带 role；macOS 装在哪都写。"""
import unittest
from types import SimpleNamespace
from unittest import mock

from patches.shared.rootfs import set_roles


class SetRoles(unittest.TestCase):
    def roles(self, system, data, **volumes):
        apfs = mock.Mock()
        ctx = SimpleNamespace(t={"volumes": volumes, "mounts": {"system_b": system, "data_b": data}}, installation=mock.Mock())
        with mock.patch.object(set_roles, "Apfs", return_value=apfs):
            set_roles.RootfsSetRoles().apply(ctx)
        changes, = apfs.update_superblocks.call_args.args
        return {n: change["role"] for n, change in changes.items()}

    def test_ios(self):
        self.assertEqual(self.roles(1, 2), {1: 1, 2: 0x40})
        self.assertEqual(self.roles(4, 5), {4: 0, 5: 0})
        self.assertEqual(self.roles(1, 5), {1: 1, 5: 0})

    def test_macos(self):
        self.assertEqual(self.roles(6, 7, volume_group=True), {6: 1, 7: 0x40})


if __name__ == "__main__":
    unittest.main()
