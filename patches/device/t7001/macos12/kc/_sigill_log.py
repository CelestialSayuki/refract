"""调试：EL0 未定义指令直接 panic 并带 pc/lr/指令字（handle_uncategorized 的 bl exception_triage 改走桩）。"""
from core.patch import Patch


class SigillLog(Patch):
    id = "kc.sigill_log"
    layer = "kc"
    feature = "macos"
    requires = ("kc.j81_clean",)
    note = "调试：EL0 SIGILL 直接 panic 带 pc/指令"

    def apply(self, ctx, art):
        from patches.device.t7001.macos12.impl.kc.sigill_log import build
        return build(ctx, art)
