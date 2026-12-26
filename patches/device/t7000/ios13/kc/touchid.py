"""Touch ID on the iOS 12 SEP for the J96 13.7 kernel."""
from core.patch import Patch
from patches.device.t7000.impl.kc import mesa_bridge
from patches.lib.kernel.image import Editor, Kernel, write_output


class KcTouchId(Patch):
    id = "kc.touchid"
    layer = "kc"
    feature = "core"
    requires = ('kc.j96_clean',)
    after = (
        'kc.native_drivers',
        'kc.wifi',
        'kc.legacy_sep',
    )
    note = "Touch ID：iOS 12 SEP 收发桥（AppleBiometricSEP）"

    def apply(self, ctx, art):
        work, ed = ctx.wk("touchid"), Editor(Kernel(art))
        mesa_bridge.install(ed, work, mesa_bridge.IOS13)
        return write_output(work, "kc.touchid.raw", ed.data)
