"""N66AP 20H392 的 System/Data 按 Refract 系统记录显式选卷。"""
from core import log
from core.patch import Patch
from patches.device.s8000.impl.dt.boot_volumes import bind_fstab, expected_paths
from ._common import edit


class BootVolumes(Patch):
    id = "dt.boot_volumes"
    layer = "dt"
    requires = ("dt.base", "dt.platform", "kc.boot_volumes")
    after = ("dt.n66_pcie", "dt.n66_wifi")
    note = "N66AP System/Data 显式选卷，保留其他 fstab 条目"

    def apply(self, ctx, art):
        try:
            # 与 N56 相同，先绑定原机卷号，最后由 dt.xnu22 统一改名。
            paths = expected_paths(ctx.t, legacy=True)
        except (KeyError, ValueError) as exc:
            log.die(f"设备树选卷失败：{exc}")
        output, _ = edit(ctx, art, "volumes", lambda tree: bind_fstab(tree, paths),
                         lambda tree: bind_fstab(tree, paths, verify=True))
        ctx.patch_reports[self.id] = paths
        return output
