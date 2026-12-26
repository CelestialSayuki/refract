"""按 N66 的实际接线校正 AppleARMPMU 读取的 TriStar 电流。"""
from struct import pack

from core import log
from core.patch import Patch
from patches.device.s8000.impl.dt.dt_patch import parse, process_bytes, properties
from patches.device.s8000.ios16.impl.kc import pmu
from patches.lib.kernel import Kernel


def check_channel(tree):
    chip = properties(tree, "arm-io/i2c0/pmu")
    charger = properties(tree, "charger")
    # 四字符选择子 adcI 按小端顺序保存，最后一个字段是 16.16 的单位倍率。
    handle = chip.get("AAPL,phandle")
    binding = charger.get("function-tristar_current")
    if (chip.get("compatible") != "pmu,d2255" or not isinstance(binding, str)
            or type(handle) is not int or not 0 < handle < 2**32
            or process_bytes(binding) != pack("<I4sII", handle, b"Icda", pmu.TRISTAR_CHANNEL, 0x10000)):
        raise ValueError("N66 TriStar 电流通道、提供者或倍率不符")


class Tristar(Patch):
    id = "kc.n66_tristar"
    layer = "kc"
    feature = "pmu"
    requires = ("kc.pmu",)
    note = "从 D2255 取回 TriStar 电流读数的换算系数"

    def apply(self, ctx, art):
        work = ctx.driver_work
        # kc.boot_volumes 已解包本次启动的设备树。
        try:
            check_channel(parse((work / "volumes.dt").read_bytes())["device-tree"])
            data, report = pmu.tristar_current(Kernel(art), Kernel(work / "n66.raw"))
        except (KeyError, ValueError) as exc:
            log.die(f"N66 TriStar 适配失败：{exc}")
        out = work / "tristar.raw"
        out.write_bytes(data)
        ctx.patch_reports[self.id] = report
        return out
