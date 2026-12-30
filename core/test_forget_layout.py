"""重建卷以后，上次记下的卷身份不能再拿来比对（#184）。"""
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from core.installation import forget_layout, restore_layout
from patches.system.ios15.rootfs import system_policy


class ForgetLayout(unittest.TestCase):
    def test_stale_identity_is_dropped(self):
        with tempfile.TemporaryDirectory() as work:
            ctx = SimpleNamespace(t=dict(name="x", build="19H422"), slot=dict(system=8, data=9),
                                  wk=lambda name: str(Path(work) / name),
                                  hook=lambda name, *args: getattr(system_policy, name)(ctx, *args))
            Path(ctx.wk("layout.json")).write_text(json.dumps(dict(
                target="x", build="19H422", system=8, data=9, volume_identity={"system": "old"})))
            restore_layout(ctx)
            self.assertEqual(ctx._ios15_volume_identity, {"system": "old"})
            forget_layout(ctx)
            self.assertIsNone(ctx._ios15_volume_identity)
            self.assertFalse(Path(ctx.wk("layout.json")).exists())


if __name__ == "__main__":
    unittest.main()
