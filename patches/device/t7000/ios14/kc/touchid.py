"""Touch ID：登记 sbio 服务，Mesa 走原机 12 的 SEP 收发桥。"""
from patches.device.t7000.kc import mesa_bridge
from patches.lib.kernel.step import KernelStep
from patches.shared.kc.sep import publish_sbio

# AppleSEPGenericTransfer（BiometricKit-233）
PROFILE = dict(
    transact=0xfffffff00694c160,
    receive=0xfffffff00694bf20,
    primitives={
        "mesa_get_endpoint": 0xfffffff00694bd7c,
        "mesa_lock": 0xfffffff00694caa0,
        "mesa_unlock": 0xfffffff00694cb3c,
        "mesa_wait": 0xfffffff00694cdac,
        "mesa_wake": 0xfffffff00694ce20,
        "mesa_alloc": 0xfffffff00694cf84,
        "mesa_free": 0xfffffff00694cf3c,
        "mesa_copy": 0xfffffff00694d0a4,
        "mesa_zero": 0xfffffff00694d0b0,
        "mesa_log": 0xfffffff006444860,
    },
    cookie_calls=(0xfffffff00696cb28, 0xfffffff00696cb5c,
                  0xfffffff00696cbb4, 0xfffffff00696cc30,
                  0xfffffff00696cc78, 0xfffffff00696cd08,
                  0xfffffff00696cdb8, 0xfffffff00696ce5c,
                  0xfffffff00696cea4, 0xfffffff00696cef4,
                  0xfffffff00696cf64, 0xfffffff00696cfa4),
    cookie_query=0xfffffff00696cd08, defines=(), fixes=(),
)


class TouchId(KernelStep):
    id = "kc.touchid"
    requires = ("kc.legacy_sep",)
    after = ("kc.rtbuddy_legacy", "kc.boot_volumes")
    note = "Touch ID：sbio 服务与 iOS 12 SEP 收发桥"

    def edit(self, ctx, ed):
        publish_sbio(ed, int(ctx.patch_reports["kc.legacy_sep"]["service_count"], 16))
        mesa_bridge.install(ed, ctx.wk("touchid"), PROFILE)
