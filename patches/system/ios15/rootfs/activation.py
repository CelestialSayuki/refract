"""15.8.8 的 mobileactivationd，做法见 shared/rootfs/activation。"""
from pathlib import Path

from patches.shared.rootfs import activation
from patches.shared.rootfs.activation import Site


class Activation(activation.Activation):
    id = "rootfs.activation"
    adapter = Path(__file__).with_name("activation.m")
    site = Site("75279a18fcfb2b7382f96c4c6e56321e58ffbccaa3d034cb16855e5076c86229", 0x100083c34, 0x1001cf158,
         (0x10003b620, 0x100022284, 0x10002813c, 0x100028150), copy_uik=(0x32884, "ff4303d1fc6f07a9"))
