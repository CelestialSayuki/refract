"""N66 回到原机系统后由 19H422 的 DumpPanic 收集日志。"""
from core.patch import Patch


class PanicLog(Patch):
    id = "kc.panic_log"
    layer = "kc"
    donor = "n66"
    requires = ("kc.j71s_clean",)
    last = True
    note = "让原机 iOS 15 的 DumpPanic 能识别目标内核的 panic 日志头"

    def apply(self, ctx, art):
        from ..impl.kc.panic_log import apply
        return apply(ctx, art, self.id)
