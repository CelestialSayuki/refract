"""iOS 裁掉的 xnu 功能编回来（见 build.py）；代码放 kextport 扩容留的空间。挂钩点按机型给，见清单的 xnu_sites。"""
import importlib

from patches.lib.kernel.step import KernelStep


class Xnu(KernelStep):
    id = "kc.xnu"
    feature = "macos"
    after = ("kc.kextport", "kc.iosurface")
    note = "iOS 裁掉的 xnu 功能编回：审计会话、setuid、SysV IPC、sendfile 等"

    def build(self, ctx, source, work):
        from patches.system.macos12.kc.xnu.build import build
        return build(source, work, importlib.import_module(ctx.t["xnu_sites"]))
