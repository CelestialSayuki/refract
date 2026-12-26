"""保留 J71s 的 iOS 16 PMU 驱动和 RTC，在原位对照 N66 的硬件参数。"""
from core import log
from core.patch import Patch
from patches.lib.kernel import Kernel


class Pmu(Patch):
    id = "kc.pmu"
    layer = "kc"
    feature = "pmu"
    donor = "n66"
    requires = ("kc.j71s_clean", "kc.boot_volumes")
    note = "D2365 原位适配 D2255 的供电轨、GPIO、中断和校准寄存器"

    def apply(self, ctx, art):
        from ..impl.kc import pmu
        out = ctx.driver_work / "pmu.raw"
        try:
            original = Kernel(art)
            data, report = pmu.adapt(original, Kernel(ctx.driver_work / f"{self.donor}.raw"))
            out.write_bytes(data)
            pmu.verify(original, Kernel(out), mapped=True, standalone=True)
        except (KeyError, ValueError) as exc:
            log.die(f"D2255 PMU 适配失败：{exc}")
        ctx.patch_reports[self.id] = report
        return out
