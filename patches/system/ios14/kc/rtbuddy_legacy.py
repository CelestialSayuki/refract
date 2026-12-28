"""14.8 的 RTBuddy 说原机 ANS 固件的旧协议，做法见 shared/kc/rtbuddy_legacy.py。"""
from patches.shared.kc import rtbuddy_legacy
from patches.shared.kc.rtbuddy_legacy import Layout


class RtbuddyLegacy(rtbuddy_legacy.RtbuddyLegacy):
    id = "kc.rtbuddy_legacy"
    layout = Layout(
        dict(STATE=0xd4, MAP_READY=0x101, PENDING_POWER=0x104, ENDPOINT="w20", BUILTINS=8),
        calls=dict(_alloc_endpoints=0xfffffff005e30754, _start_endpoint=0xfffffff005e30b9c,
                   _enabled_map_low=0xfffffff005e39214, _enabled_map_high=0xfffffff005e39214,
                   _set_state=0xfffffff005e316ec, _power_change=0xfffffff005e38bc8, _bad_map=0xfffffff005e408fc),
        jumps=dict(_dispatch_resume=0xfffffff005e30bd4, _dispatch_aux=0xfffffff005e30c80,
                   _dispatch_analytics=0xfffffff005e30d54, _dispatch_generic=0xfffffff005e30c30),
        sites=((0xfffffff005e38e9c, 0x71002d1f, 0x7100291f),        # HELLO 最低版本
               (0xfffffff005e38ea8, 0x71002d1f, 0x7100291f),        # HELLO 最高版本
               (0xfffffff005e38ed0, 0xd2800169, 0xd2800069),        # HELLO 应答
               (0xfffffff005e38ed4, 0xf2a00169, 0xf2a00149),
               (0xfffffff005e408d4, 0x5280016a, 0x5280014a),        # 报错里的版本
               (0xfffffff005e38f2c, 0xd10143ff, "_legacy_map"),
               (0xfffffff005e30bd0, 0x7100203f, "_legacy_endpoint_dispatch"),
               (0xfffffff005e30cc8, 0x528000c1, 0x528003e1),        # aux 端点 31
               (0xfffffff005e29f78, 0x528000e4, 0x52800404),        # analytics 端点 32
               (0xfffffff005e29fd8, 0x528000e4, 0x52800404),
               (0xfffffff005e33798, 0x51007c33, 0x51001433)))  # 用户端点从 6 起
