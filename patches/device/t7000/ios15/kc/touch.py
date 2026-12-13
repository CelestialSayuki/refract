"""Use native N56 touch parameters with the iOS 15 SPI driver."""
from pathlib import Path

from core.patch import Patch
from patches.lib.kernel import Kernel
from patches.device.t7000.impl.kc.multitouch import touch
from patches.device.t7000.impl.model import device_model


class Touch(Patch):
    id = "kc.touch"
    layer = "kc"
    feature = "touch"
    requires = ("kc.chestnut_kext",)
    after = ("kc.chestnut_kext",)
    note = "N56 触摸 personality"

    def apply(self, ctx, art):
        native = Kernel(Path(ctx.derived_root) / ctx.native / "kernel.raw")
        output = Path(ctx.wk("kc.touch.raw"))
        output.write_bytes(touch(native, Kernel(art), device_model(ctx)))
        return str(output)
