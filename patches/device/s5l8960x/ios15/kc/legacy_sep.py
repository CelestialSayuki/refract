"""12.5.8 的 SEP 固件配 15.8.8 内核：与 N56 的 15 完全相同。它要改 AppleSSE，得赶在搬驱动（会剥掉它）之前。"""
from patches.system.ios15.kc.legacy_sep import LegacySep as Base


class LegacySep(Base):
    id = "kc.legacy_sep"
    feature = "core"
    after = ()
