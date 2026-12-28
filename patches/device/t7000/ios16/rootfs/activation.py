"""16.7.16 mobileactivationd 的 UIK 改用 SEA 引用密钥（15 rootfs/activation_legacy_sep 的 16 版）。"""
from patches.system.ios16.rootfs import activation


class Activation(activation.Activation):
    id = "rootfs.activation"
