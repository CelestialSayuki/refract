"""16 的 mobileactivationd，做法见 shared/rootfs/activation。"""
from pathlib import Path

from patches.shared.rootfs import activation
from patches.shared.rootfs.activation import Site


class Activation(activation.Activation):
    id = "rootfs.activation"
    adapter = Path(__file__).with_name("activation.m")
    site = Site("bacffe352e6768c47615ccf5a6823ba0d48984ead504e59dbce48cb4733e4a58", 0x1000908bc, 0x1001bfa84,
         (0x100042f80, 0x1000070ac, 0x100021124, 0x100021164, 0x10002c948))
