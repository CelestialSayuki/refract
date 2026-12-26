"""N66 的 System 是逐文件安装的非封印卷。"""
from core.patch import Patch


class SystemVolume(Patch):
    id = "kc.n66_system_volume"
    layer = "kc"
    requires = ("kc.boot_volumes",)
    after = ("kc.panic_log",)
    last = True
    note = "仅在 N66 移植内核中跳过已挂载根卷的封印认证"

    def apply(self, ctx, art):
        from ..impl.kc.system_volume import apply
        return apply(ctx, art, self.id)
