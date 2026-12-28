"""15.8.8 的 RTBuddy 说原机 ANS 固件的旧协议，做法见 shared/kc/rtbuddy_legacy.py。"""
from patches.shared.kc import rtbuddy_legacy
from patches.shared.kc.rtbuddy_legacy import Layout


class RtbuddyLegacy(rtbuddy_legacy.RtbuddyLegacy):
    id = "kc.rtbuddy_legacy"
    layout = Layout(
        dict(STATE=0x148, MAP_READY=0x101, PENDING_POWER=0x104, ENDPOINT="w22", BUILTINS=11, SET_STATE_SLOT=0x5c0),
        calls=dict(_alloc_endpoints=0xfffffff005c26ae8, _start_endpoint=0xfffffff005c27680,
                   _enabled_map_low=0xfffffff005c32bcc, _enabled_map_high=0xfffffff005c32bcc,
                   _power_change=0xfffffff005c32470, _bad_map=0xfffffff005c40580),
        jumps=dict(_dispatch_resume=0xfffffff005c276a0, _dispatch_aux=0xfffffff005c277e0,
                   _dispatch_analytics=0xfffffff005c27818, _dispatch_generic=0xfffffff005c277c4),
        sites=((0xfffffff005c32744, 0x7100311f, 0x7100291f),
               (0xfffffff005c32750, 0x7100311f, 0x7100291f),
               (0xfffffff005c32780, 0xd2800189, 0xd2800069),
               (0xfffffff005c32784, 0xf2a00189, 0xf2a00149),
               (0xfffffff005c3288c, 0x5280018a, 0x5280014a),
               (0xfffffff005c328bc, 0xd10143ff, "_legacy_map"),
               (0xfffffff005c2769c, 0x71002c3f, "_legacy_endpoint_dispatch"),
               (0xfffffff005c277ec, 0x528000c1, 0x528003e1),
               (0xfffffff005c243a0, 0x528000e4, 0x52800404),
               (0xfffffff005c2bb98, 0x51007c33, 0x51001433)),
        text=(0xfffffff005c18000, 0x29fb8, "04bf6d673e654ba307bdcbca06905f35116ff2887f93745aff7248c3e80e2803"))
