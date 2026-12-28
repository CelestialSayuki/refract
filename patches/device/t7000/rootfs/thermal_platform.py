"""13、14 的 thermalmonitord 放回原机的温控模型和休眠判断。"""
from core.overlay import SourceItem, SourceOverlay
from patches.device.t7000.rootfs.thermal.build import DAEMON, prepare


class ThermalPlatform(SourceOverlay):
    id = "rootfs.thermal_platform"
    feature = "core"
    versions = ("ios13", "ios14")
    note = "内置原生 N56 温控模型与正常休眠判断"
    items = (
        SourceItem(source="patch:daemon", dest=DAEMON, op="copy",
                   depends_on_signing=True, mode=0o755, uid=0, gid=0),
    )

    def patch(self, ctx, name, item):
        return prepare(ctx)[name]
