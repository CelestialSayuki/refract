from core.patch import Patch


class DeviceTree(Patch):
    id = "dt.base"
    layer = "dt"
    scope = "device"
    role = "base"
    note = "N66AP 19H422 原始设备树"

    def apply(self, ctx, art=None):
        raw = ctx.wk("DeviceTree.raw")
        ctx.tools.img4_extract(ctx.derived("n66_dt"), raw)
        return raw
