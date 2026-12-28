"""Touch ID：Mesa 走原机 12 的 SEP 收发桥。"""
from patches.device.t7000.kc import mesa_bridge
from patches.lib.kernel.step import KernelStep

# iOS 13.7 AppleBiometricSEP (BiometricKit-187) has the same transact/receive bodies and
# object layout (+0x10 event, +0x28 endpoint, +0x38 lock, +0x50/+0x68 buffers) with a
# 0x28-byte transfer state. Mesa-605 uses the same flattened SEP operation numbers as 14.8,
# and obtains endpoint 8 through endpointForHandle, so no sbio service needs publishing.
PROFILE = dict(
    transact=0xfffffff0069dba54,
    receive=0xfffffff0069db6ec,
    primitives={
        "mesa_get_endpoint": 0xfffffff0069db48c,
        "mesa_lock": 0xfffffff0069d9bb8,
        "mesa_unlock": 0xfffffff0069d9c90,
        "mesa_wait": 0xfffffff0069d9f50,
        "mesa_wake": 0xfffffff0069d9fc0,
        "mesa_alloc": 0xfffffff0069e1118,   # IOMalloc
        "mesa_free": 0xfffffff0069e10c4,    # IOFree
        "mesa_copy": 0xfffffff0069e1388,
        "mesa_zero": 0xfffffff0069e1394,
        "mesa_log": 0xfffffff0069e110c,     # IOLog
    },
    cookie_calls=(0xfffffff0069f394c, 0xfffffff0069f3978,
                  0xfffffff0069f39bc, 0xfffffff0069f3a30,
                  0xfffffff0069f3a80, 0xfffffff0069f3af8,
                  0xfffffff0069f3b98, 0xfffffff0069f3c38,
                  0xfffffff0069f3c78, 0xfffffff0069f3cc0),
    cookie_query=0xfffffff0069f3af8,
    defines=("-DMESA_COMPACT_STATE",),
    # 13.7 selects 0x51/0x52 for the cookie message that 14.8 sends as operation 0;
    # cinc w1, w8, ne -> mov w1, #0 keeps both on the bridge's 12 type 0x4c path.
    fixes=((0xfffffff0069f3a60, 0x1a880501, 0x52800001),),
)


class TouchId(KernelStep):
    id = "kc.touchid"
    after = ("kc.native_drivers", "kc.wifi", "kc.legacy_sep")
    note = "Touch ID：iOS 12 SEP 收发桥"

    def edit(self, ctx, ed):
        mesa_bridge.install(ed, ctx.wk("touchid"), PROFILE)
