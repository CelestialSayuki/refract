"""Opt-in native palera1n XNU21 KPF, ordered last among the hardware KC leaves."""
from core import firmware
from core.patch import Patch
from core.jailbreak_mode import selected_mode
from patches.shared.impl.kc.palera1n import build


class Palera1n(Patch):
    id = 'kc.palera1n'
    layer = 'kc'
    feature = 'palera1n'
    scope = 'version'
    requires = ('kc.j96_clean',)
    after = ("kc.boot_volumes", "kc.legacy_sep", "kc.rtbuddy_legacy", "kc.touchid", "kc.paleinfo_runtime")
    note = 'XNU21 palera1n generic KPF：原KC匹配、当前KC逐字节合并；SSV绝不rename，livefs由后续leaf负责'

    def apply(self, ctx, art):
        stock = firmware.get('j96-19H422/kernel.raw')
        ctx.patch_reports[self.id] = report = build(stock, art, ctx.wk('palera1n-kpf'),
                                                    selected_mode(ctx.t) or 'rootless', ssv=True)
        return report['output_kernel']
