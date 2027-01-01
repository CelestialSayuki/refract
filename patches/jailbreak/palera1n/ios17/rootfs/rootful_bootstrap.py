"""做法同 16（jailbreak/palera1n/ios16/rootfs/rootful_bootstrap.py），bootstrap 换成上游给 iOS 17 的 CF2000。"""
from patches.jailbreak.palera1n.ios16.rootfs import rootful_bootstrap
from patches.jailbreak.palera1n.upstream import artifacts


class RootfulBootstrap(rootful_bootstrap.RootfulBootstrap):
    id = "rootfs.rootful_bootstrap"
    note = "CF2000 rootful bootstrap + dropbear"
    sources = artifacts.ROOTFUL_PROFILE.with_name("rootful-sources-2000.json")
    bootstrap = "bootstrap-2000.tar.zst"
    offline_debs = ("dhinakg-keyring_2023.04.02_all-rootful-2000.deb", "libkrw0-tfp0_1.1.1_iphoneos-arm-2000.deb")
