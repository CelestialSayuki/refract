"""喇叭功放配置表（dt.speaker_safety）。"""
import unittest

from patches.device.t7001.macos12.dt import speaker_safety as spk


class SpeakerSafetyTest(unittest.TestCase):
    def tree(self, config):
        return b"head" + spk.HEADER + config + b"tail"

    def test_changes_only_both_gains(self):
        old = self.tree(spk.STOCK * 2)
        new = spk.patch_tree(old)
        start = 4 + len(spk.HEADER)
        self.assertEqual([i - start for i in range(len(old)) if old[i] != new[i]], [1, 17])
        self.assertEqual((new[start + 1], new[start + 17]), (0x10, 0x10))
        self.assertEqual(spk.patch_tree(new), new)

    def test_rejects_unknown_config(self):
        """补丁打不上必须报错：内核里没有别的地方再压增益。"""
        half = spk.SAFE + spk.STOCK
        for data in (b"none", self.tree(b"\0" * 32), self.tree(half), self.tree(spk.STOCK * 2) * 2):
            with self.assertRaises(ValueError):
                spk.patch_tree(data)


if __name__ == "__main__":
    unittest.main()
