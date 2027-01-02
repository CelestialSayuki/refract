"""iOS 16：CF1900。做法见 jailbreak/palera1n/rootfs/rootless_bootstrap.py。"""
from patches.jailbreak.palera1n.rootfs import rootless_bootstrap
from patches.jailbreak.palera1n.upstream import artifacts


class RootlessBootstrap(rootless_bootstrap.RootlessBootstrap):
    id = "rootfs.rootless_bootstrap"
    sources = artifacts.PROFILE.with_name("rootless-sources-1900.json")
