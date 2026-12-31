"""同 macOS 12，见 system/macos12/kc/lse_emul.py；14 没有 copyio 恢复表，由 lib/kernel/lse_emul.py 认出来换做法。"""
from patches.system.macos12.kc import lse_emul


class LseEmul(lse_emul.LseEmul):
    id = "kc.lse_emul"
