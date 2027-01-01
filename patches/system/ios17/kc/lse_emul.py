"""和 16 相同，见 system/ios16/kc/lse_emul.py。"""
from patches.system.ios16.kc import lse_emul


class LseEmul(lse_emul.LseEmul):
    id = "kc.lse_emul"
