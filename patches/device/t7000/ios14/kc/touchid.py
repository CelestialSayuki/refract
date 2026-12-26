"""Touch ID：登记 sbio 服务，Mesa 走原机 12 的 SEP 收发。"""
from patches.device.t7000.impl.kc import mesa_bridge
from patches.shared.impl.kc.sep import publish_sbio
from patches.system.ios14.impl.kc.adapter import Transform
from patches.lib.kernel.image import Editor


class TouchId(Transform):
    id = "kc.touchid"
    feature = "core"
    requires = ("kc.legacy_sep",)
    note = "Touch ID：sbio endpoint 8 与 iOS 12 SEP 收发桥"

    def transform(self, ctx, kernel):
        ed = Editor(kernel)
        publish_sbio(ed, int(ctx.patch_reports["kc.legacy_sep"]["service_count"], 16))
        mesa_bridge.install(ed, ctx.wk("mesa-bridge"))
        return ed.data, dict(caves=ed.caves)
