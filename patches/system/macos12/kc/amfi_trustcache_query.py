"""放开 AMFI 的 trustcache 查询（mac_policy_syscall），authd / 系统偏好设置对改写过的系统二进制做 anchor apple 校验要用。"""
from patches.lib.kernel.step import KernelStep
from patches.system.macos12.kc import _sites

OLD, NEW = 0x36000AE0, 0xD503201F            # tbz w0, #0, deny → nop
ENTITLEMENT = b"com.apple.private.amfi.can-check-trust-cache"


class AmfiTrustcacheQuery(KernelStep):
    id = "kc.amfi_trustcache_query"
    feature = "macos"
    note = "放开 AMFI 信任缓存查询（anchor apple 求值要用），authd/系统偏好设置才认改写后的系统进程"

    def edit(self, ctx, ed):
        cfg = _sites.load(ctx, "AMFI_TRUSTCACHE_QUERY")
        kernel = ed.kernel
        va = cfg["entitlement_va"]
        if va is not None:
            if kernel.read(va, len(ENTITLEMENT)) != ENTITLEMENT:
                raise ValueError("AMFI can-check-trust-cache 入口变化")
        elif ENTITLEMENT not in kernel.data:
            raise ValueError("AMFI can-check-trust-cache 入口变化")
        ed.write(cfg["site"], OLD, NEW)
