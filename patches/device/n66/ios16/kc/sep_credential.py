"""N66AP 原机 SEP 与 J71s ACM 的帧格式适配。"""
from core import log
from core.patch import Patch
from ..impl.kc import sep_credential


class SepCredential(Patch):
    id = sep_credential.PATCH_ID
    layer = "kc"
    feature = "sep"
    donor = "n66"
    requires = ("kc.j71s_clean",)
    after = ("kc.touch", "kc.charging", "kc.display", "kc.hsic_match")
    note = "N66AP 19H422 SCRD request 4 原机收发格式"

    def apply(self, ctx, art):
        try:
            return sep_credential.apply(ctx, art)
        except (ValueError, KeyError) as exc:
            log.die(f"N66 ACM 格式适配失败：{exc}")
