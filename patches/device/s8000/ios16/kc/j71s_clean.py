from core.patch import Patch


class J71sKernel(Patch):
    id = "kc.j71s_clean"
    layer = "kc"
    role = "base"
    note = "J71sAP 20H392 原始内核缓存"

    def apply(self, ctx, art=None):
        from ..impl.kc.drivers import unpack
        return unpack(ctx)
