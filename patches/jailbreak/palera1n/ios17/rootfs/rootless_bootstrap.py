"""和 16 相同：上游 palera1n 给 CF2000 的 rootless 用的也是 CF1900。"""
from patches.jailbreak.palera1n.ios16.rootfs import rootless_bootstrap


class RootlessBootstrap(rootless_bootstrap.RootlessBootstrap):
    id = "rootfs.rootless_bootstrap"
