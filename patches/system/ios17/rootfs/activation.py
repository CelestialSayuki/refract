"""17 的 mobileactivationd，做法见 shared/rootfs/activation.py。16 的第 5 处（UCRT 修复）在 17 里走类型 9/10 的 DCRT，不改。"""
from patches.shared.rootfs.activation import Site
from patches.system.ios16.rootfs import activation


class Activation(activation.Activation):
    id = "rootfs.activation"
    defines = ("-DACTION_RETURNS_BOOL",)
    checkpoint_version = "bool-result-v1"
    site = Site("0ebf4d4fda66dd5777515c471d589da25921d80d4dc86a7cde180e9e9f15e05b", 0x100053660, 0x1001ef1c4,
                (0x100047e20, 0x100005a54, 0x10002235c, 0x1000223b0), w0=8)
