"""setiopolicy_np 的 DARWIN_BG scope 返回成功（iOS 内核默认返回 ENOTSUP，macOS xpcproxy 会断言崩溃）。"""
from patches.lib.kernel.step import KernelStep
from patches.system.macos12.kc import _sites

OLD, NEW = 0x528005A0, 0x52800000          # mov w0, #0x2d → mov w0, #0


class IopolicyDarwinBg(KernelStep):
    id = "kc.iopolicy_darwin_bg"
    feature = "macos"
    note = "setiopolicy_np 的 DARWIN_BG scope 返回成功（xpcproxy 设置失败会断言）"

    def edit(self, ctx, ed):
        site = _sites.load(ctx, "IOPOLICY_DARWIN_BG")
        ed.write(site, OLD, NEW)
