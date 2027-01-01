"""tvOS 17.6.1 的 RTBuddy 说原机 ANS 固件的旧协议，做法见 shared/kc/rtbuddy_legacy.py。

和 16 的不同：握手里设状态改成直接调用（不走虚表）；两处版本比较用的寄存器是 w8。
"""
from patches.shared.kc import rtbuddy_legacy
from patches.shared.kc.rtbuddy_legacy import Layout


class RtbuddyLegacy(rtbuddy_legacy.RtbuddyLegacy):
    id = "kc.rtbuddy_legacy"
    layout = Layout(
        dict(STATE=0x140, MAP_READY=0x109, PENDING_POWER=0x10c, ENDPOINT="w22", BUILTINS=11),
        calls=dict(_alloc_endpoints=0xfffffff0067c2418, _start_endpoint=0xfffffff0067c30e8,
                   _enabled_map_low=0xfffffff0067cf70c, _enabled_map_high=0xfffffff0067cf70c,
                   _set_state=0xfffffff0067c3ff4, _power_change=0xfffffff0067cefdc, _bad_map=0xfffffff0067de9f8),
        jumps=dict(_dispatch_resume=0xfffffff0067c3108, _dispatch_aux=0xfffffff0067c3250,
                   _dispatch_analytics=0xfffffff0067c3288, _dispatch_generic=0xfffffff0067c3234),
        sites=((0xfffffff0067cf2b0, 0x7100311f, 0x7100291f),
               (0xfffffff0067cf2c0, 0x7100311f, 0x7100291f),
               (0xfffffff0067cf2e8, 0xd2800189, 0xd2800069),
               (0xfffffff0067cf2ec, 0xf2a00189, 0xf2a00149),
               (0xfffffff0067cf3f0, 0x5280018a, 0x5280014a),
               (0xfffffff0067cf418, 0xd10143ff, "_legacy_map"),
               (0xfffffff0067c3104, 0x71002c3f, "_legacy_endpoint_dispatch"),
               (0xfffffff0067c325c, 0x528000c1, 0x528003e1),
               (0xfffffff0067bec84, 0x528000e4, 0x52800404),
               (0xfffffff0067c809c, 0x51007c33, 0x51001433)),
        text=(0xfffffff0067b0000, 0x30d7c, "9b837f4f1186e211fd96c4785908005c9468a7814f554e8b7dea8cf0e9e68f51"))
