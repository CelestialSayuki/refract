"""Install the native iOS 12 Mesa transport in the iOS 14.8 or 13.7 kernel."""
from pathlib import Path

from patches.lib.kernel.cave import allocate_nearest
from patches.lib.epitaxy import isa
from patches.lib.kernel.macho_object import compile_payload

# iOS 14.8 AppleSEPGenericTransfer (BiometricKit-233).
TRANSACT = 0xfffffff00694c160
RECEIVE = 0xfffffff00694bf20
PRIMITIVES = {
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
}
COOKIE_CALLS = (0xfffffff00696cb28, 0xfffffff00696cb5c,
                0xfffffff00696cbb4, 0xfffffff00696cc30,
                0xfffffff00696cc78, 0xfffffff00696cd08,
                0xfffffff00696cdb8, 0xfffffff00696ce5c,
                0xfffffff00696cea4, 0xfffffff00696cef4,
                0xfffffff00696cf64, 0xfffffff00696cfa4)

IOS14 = dict(
    transact=TRANSACT, receive=RECEIVE, primitives=PRIMITIVES,
    cookie_calls=COOKIE_CALLS, cookie_query=0xfffffff00696cd08, defines=(), fixes=(),
)

# iOS 13.7 AppleBiometricSEP (BiometricKit-187) has the same transact/receive bodies and
# object layout (+0x10 event, +0x28 endpoint, +0x38 lock, +0x50/+0x68 buffers) with a
# 0x28-byte transfer state. Mesa-605 uses the same flattened SEP operation numbers as 14.8,
# and obtains endpoint 8 through endpointForHandle, so no sbio service needs publishing.
IOS13 = dict(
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


def patch_cookies(ed, calls, query):
    """SeaCookie 的原消息子类型被新系统摊平进操作号：mov w7, #0 → orr w7, w19, #0x80000000（查询再带 bit30）。"""
    for call in calls:
        ed.write(call - 4, 0x52800007, 0x32020667 if call == query else 0x32010267)


def install(ed, work, profile=IOS14):
    transact, receive = profile["transact"], profile["receive"]
    payload = compile_payload(Path(__file__).with_name("mesa_transport.c"), work, profile["defines"])
    base = allocate_nearest(ed.kernel, payload.size, transact)
    code, labels = payload.link(base, profile["primitives"])
    ed.place(base, code)
    ed.write(transact, 0xd10283ff, isa.b(transact, base + labels["mesa_transact"]))
    ed.write(receive, 0xd10203ff, isa.b(receive, base + labels["mesa_receive"]))
    patch_cookies(ed, profile["cookie_calls"], profile["cookie_query"])
    for address, before, after in profile["fixes"]:
        ed.write(address, before, after)
