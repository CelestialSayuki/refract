"""Touch ID：登记 sbio 服务，Mesa 走原机 12 的 SEP 收发桥。"""
from patches.device.t7000.kc import mesa_bridge
from patches.lib.kernel.step import KernelStep
from patches.shared.kc.sep import publish_sbio


class TouchId(KernelStep):
    id = "kc.touchid"
    requires = ("kc.legacy_sep",)
    after = ("kc.rtbuddy_legacy", "kc.boot_volumes")
    note = "Touch ID：sbio 服务与 iOS 12 SEP 收发桥"

    def edit(self, ctx, ed):
        publish_sbio(ed, int(ctx.patch_reports["kc.legacy_sep"]["service_count"], 16))
        mesa_bridge.install(ed, ctx.wk("touchid"))
