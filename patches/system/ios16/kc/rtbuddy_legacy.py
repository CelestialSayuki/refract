"""tvOS 16.6 的 RTBuddy 说原机 ANS 固件的旧协议，做法见 shared/kc/rtbuddy_legacy.py。"""
from patches.shared.kc import rtbuddy_legacy
from patches.shared.kc.rtbuddy_legacy import Layout


class RtbuddyLegacy(rtbuddy_legacy.RtbuddyLegacy):
    id = "kc.rtbuddy_legacy"
    layout = Layout(
        dict(STATE=0x140, MAP_READY=0x109, PENDING_POWER=0x10c, ENDPOINT="w22", BUILTINS=11, SET_STATE_SLOT=0x5c0),
        calls=dict(_alloc_endpoints=0xfffffff0068ae5f8, _start_endpoint=0xfffffff0068af1e4,
                   _enabled_map_low=0xfffffff0068bae08, _enabled_map_high=0xfffffff0068bae08,
                   _power_change=0xfffffff0068ba6d0, _bad_map=0xfffffff0068c91f8),
        jumps=dict(_dispatch_resume=0xfffffff0068af204, _dispatch_aux=0xfffffff0068af34c,
                   _dispatch_analytics=0xfffffff0068af384, _dispatch_generic=0xfffffff0068af330),
        sites=((0xfffffff0068ba9ac, 0x7100313f, 0x7100293f),
               (0xfffffff0068ba9bc, 0x7100313f, 0x7100293f),
               (0xfffffff0068ba9e4, 0xd2800189, 0xd2800069),
               (0xfffffff0068ba9e8, 0xf2a00189, 0xf2a00149),
               (0xfffffff0068baad4, 0x5280018a, 0x5280014a),
               (0xfffffff0068baafc, 0xd10143ff, "_legacy_map"),
               (0xfffffff0068af200, 0x71002c3f, "_legacy_endpoint_dispatch"),
               (0xfffffff0068af358, 0x528000c1, 0x528003e1),
               (0xfffffff0068ab9b4, 0x528000e4, 0x52800404),
               (0xfffffff0068b3914, 0x51007c33, 0x51001433)),
        text=(0xfffffff00689f000, 0x2c214, "a0eb8ebc986f98edd6d7db6095ca0e85b173721681b7627f950f3bdec72897de"))
