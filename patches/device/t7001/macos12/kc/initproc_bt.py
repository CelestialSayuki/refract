"""调试：launchd 退出导致的 "initproc failed" panic 换成带用户态 pc/lr/栈回溯的 panic（实现见 impl/kc/initproc_bt）。"""
from core.patch import Patch


class InitprocBt(Patch):
    id = "kc.initproc_bt"
    layer = "kc"
    feature = "macos"
    requires = ("kc.j81_clean",)
    note = "调试：launchd 退出时 panic 带用户态回溯"

    def apply(self, ctx, art):
        from patches.device.t7001.macos12.impl.kc.initproc_bt import build
        return build(ctx, art)
