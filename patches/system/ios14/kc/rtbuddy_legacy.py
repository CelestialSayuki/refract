"""ANS：保留 N56 原机 ANS 固件，让 14.8 的 RTBuddy 讲旧协议（0xA 握手、旧端点表）。"""
from pathlib import Path

from patches.shared.impl.kc.rtbuddy_legacy import adapt
from patches.system.ios14.impl.kc.adapter import Transform


class AnsRTBuddy(Transform):
    id = "kc.rtbuddy_legacy"
    feature = "core"
    after = ("kc.legacy_sep",)
    note = "原机 ANS 固件的 RTBuddy 0xA 通信"

    def transform(self, ctx, kernel):
        return adapt(kernel, "ios14", Path(ctx.wk("rtbuddy-legacy.o")).parent)
