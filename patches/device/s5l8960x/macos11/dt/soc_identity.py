"""关于本机显示芯片名、核心数、内存类型，见 system/macos12/dt/soc_identity.py。"""
from patches.system.macos12.dt import soc_identity


class SocIdentity(soc_identity.SocIdentity):
    id = "dt.soc_identity"
