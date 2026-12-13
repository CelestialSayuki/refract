"""N56 原生触摸 personality。"""
from patches.device.t7000.ios14.kc._adapter import Transform
from patches.device.t7000.ios14.impl.kc.hardware import touch


class Touch(Transform):
    id = "kc.touch"
    feature = "touch"
    requires = ("kc.chestnut_kext",)
    after = ("kc.sn2400",)
    note = "N56 原生触摸参数"

    def transform(self, ctx, kernel, source):
        from patches.device.t7000.impl.kc.sn2400.macho import Kernel
        from patches.device.t7000.impl.model import device_model
        model = device_model(ctx)
        return touch(Kernel(source / ctx.native / "kernel.raw"), kernel, model), {"model": model}
