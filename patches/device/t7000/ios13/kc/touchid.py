"""Touch ID：Mesa 走原机 12 的 SEP 收发桥。"""
from patches.device.t7000.kc import mesa_bridge
from patches.lib.kernel.step import KernelStep


class TouchId(KernelStep):
    id = "kc.touchid"
    after = ("kc.native_drivers", "kc.wifi", "kc.legacy_sep")
    note = "Touch ID：iOS 12 SEP 收发桥"

    def edit(self, ctx, ed):
        mesa_bridge.install(ed, ctx.wk("touchid"), mesa_bridge.IOS13)
