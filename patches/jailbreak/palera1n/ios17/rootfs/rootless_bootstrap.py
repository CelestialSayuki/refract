"""和 16 相同，见 jailbreak/palera1n/ios16/rootfs/rootless_bootstrap.py。"""
from patches.jailbreak.palera1n.ios16.rootfs import rootless_bootstrap


class RootlessBootstrap(rootless_bootstrap.RootlessBootstrap):
    id = "rootfs.rootless_bootstrap"
