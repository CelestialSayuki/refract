"""iOS 15：CF1800。做法见 jailbreak/palera1n/rootfs/rootless_bootstrap.py。"""
from patches.jailbreak.palera1n.rootfs import rootless_bootstrap
from patches.jailbreak.palera1n.upstream import artifacts


class RootlessBootstrap(rootless_bootstrap.RootlessBootstrap):
    id = "rootfs.rootless_bootstrap"
    sources = artifacts.PROFILE
