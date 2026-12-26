"""运行时 paleinfo 导出，排在 KPF 与 SSV 之前。"""
from core.jailbreak_mode import selected_mode
from core.patch import Patch
from patches.shared.impl.kc.paleinfo_runtime import build


class PaleinfoRuntime(Patch):
    id = 'kc.paleinfo_runtime'
    layer = 'kc'
    feature = 'palera1n'
    requires = ('kc.boot_volumes',)
    after = ("kc.legacy_sep", "kc.rtbuddy_legacy", "kc.touchid")
    note = '真实运行时 PC 计算 kbase/kslide；root-only AMFI paleinfo v2 导出，不提供 KRW/假 offsetcache'

    def apply(self, ctx, art):
        ctx.patch_reports[self.id] = report = build(
            art, ctx.wk('paleinfo-runtime'), 'ios15', 'disk0s1', ctx.t['mounts']['system_b'], selected_mode(ctx.t))
        return report['output_kernel']
