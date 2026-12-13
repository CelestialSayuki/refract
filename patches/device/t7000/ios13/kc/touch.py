# -*- coding: utf-8 -*-
"""把 J96 触摸 personality 改为原机的匹配名称、fll-mval 与合并参数。"""
from core.patch import Patch
from core.impl import transform
from patches.device.t7000.impl.model import hw


class KcTouch(Patch):
    id = "kc.touch"
    layer = "kc"
    role = "transform"
    feature = "touch"
    scope = "version"
    requires = ('kc.pmu_d2186', 'kc.chestnut_kext')
    note = "触摸 personality J96 → 原机"

    def apply(self, ctx, art):
        return transform(ctx, "kc/touch.py", art, "mt", extra=("--board", ctx.native, "--merge", hw(ctx).TOUCH_MERGE))
