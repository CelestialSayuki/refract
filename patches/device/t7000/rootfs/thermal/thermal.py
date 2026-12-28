"""thermalmonitord 放回原机的温控模型和休眠判断：没有本机的产品类时模型是空的，读不到传感器，也不肯休眠。

13、14  模型编好接在程序里（build.py），各系统填 profile。
15、16  程序用 chained fixups：把 12.5.8 原生 ThermalMonitor 里本机产品类的三个方法搬进来，产品工厂入口先比产品 ID 再选它（embed.py）。
        两台共用同一份 ThermalMonitor，产品类名、滤波状态字数按 devices/ 的 thermal。
"""
from pathlib import Path

from core.overlay import SourceItem, SourceOverlay
from patches.lib.model import device_model
from patches.lib.userland import macho_patch
from patches.device.t7000.rootfs.thermal import build
from patches.device.t7000.rootfs.thermal.embed import embed

NATIVE = "System/Library/Watchdog/ThermalMonitor.bundle/ThermalMonitor"


class Thermal(SourceOverlay):
    id = "rootfs.thermal"
    versions = ("ios13", "ios14", "ios15", "ios16")
    requires = ("rootfs.base_stream", "rootfs.model_files")
    note = "原机温控模型与正常休眠判断"
    profile = None              # 13、14 填 ThermalProfile，见 <系统>/rootfs/thermal.py
    items = (SourceItem(source="patch:thermalmonitord", dest=build.DAEMON, op="patch", depends_on_signing=True, mode=0o755, uid=0, gid=0),)

    def patch(self, ctx, name, item):
        work, source = Path(ctx.wk("thermal")), Path(ctx.mount_userland()) / build.DAEMON
        work.mkdir(parents=True, exist_ok=True)
        output = work / name
        if self.profile:
            output.write_bytes(build.build(source, work, self.profile))
        else:
            native = Path(ctx.mount_rootfs(ctx.native)) / NATIVE        # donor 快照里没有它
            output.write_bytes(embed(source.read_bytes(), native.read_bytes(), device_model(ctx))[0])
        macho_patch.sign(output, macho_patch.PRESERVE, *macho_patch.PAGE_4K, verify=True)
        return str(output)
