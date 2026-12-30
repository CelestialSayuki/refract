"""苹果自己的 bug（patches/apple_bugs）：单独归一类，能整组排除。"""
import unittest

from core import patch
from core.context import load_target
from patches.apple_bugs.rootfs.cdp_strings import complete
from patches.groups import table


class AppleBugs(unittest.TestCase):
    def test_own_group(self):
        for system, count in (("ios13", 4), ("ios14", 4), ("ios15", 6), ("ios16", 5)):
            target = load_target(f"j72-{system}")
            steps = [step for step in patch.select(target)["rootfs"] if ".apple_bugs." in type(step).__module__]
            with self.subTest(system=system):
                self.assertEqual(len(steps), count)
                self.assertLessEqual({step.id for step in steps}, set(table(target)["apple.bugs"][1]))
                target["exclude"] = [*target.get("exclude", []), "apple.bugs"]
                self.assertFalse([step.id for step in patch.select(target)["rootfs"] if step.id.startswith("apple.")])

    def test_password_strings_copied_from_passcode(self):
        table = {"REMOTE_SECRET_ENTRY_MESSAGE_SAME_PASSCODE_IPAD": "a", "REMOTE_SECRET_ENTRY_MESSAGE_SAME_PASSCODE_MAC": "b",
                 "REMOTE_SECRET_ENTRY_MESSAGE_SAME_PASSWORD_MAC": "c", "OTHER_PASSCODE": "d"}
        self.assertEqual(complete(table), {**table, "REMOTE_SECRET_ENTRY_MESSAGE_SAME_PASSWORD_IPAD": "a"})


if __name__ == "__main__":
    unittest.main()
