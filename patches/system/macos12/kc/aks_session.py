"""AppleSEPKeyStore 用户的会话钥匙包（句柄 -3）在 iOS 上按 persona 索引，macOS 没有 multi-user persona。

macOS 上所有进程都在同一个 persona（100）里，登录用户与系统守护进程靠 audit session（auid）区分。
这里把会话句柄 -3 的查询从 persona_id 改成 auid（系统守护进程 auid = -1 落回设备包）。
"""
from patches.lib.kernel.step import KernelStep
from patches.system.macos12.kc import _sites


class AksSession(KernelStep):
    id = "kc.aks_session"
    feature = "macos"
    note = "AppleSEPKeyStore 会话句柄 -3 按 auid 取登录用户的钥匙包，系统守护进程取设备包"

    def edit(self, ctx, ed):
        for va, old, new in _sites.load(ctx, "AKS_SESSION"):
            ed.write(va, old, new)
