"""A7 iPad 能装的系统，机型差异见各机型的清单（ports/j72.py 等）。

13～15 的内核和系统镜像都用 iPad mini 4（J96，A8）同版本的：A7 独有的驱动从 12.5.8 内核搬进来（patches/device/s5l8960x/）。
卷表取自它的蜂窝版（J97）。
"""
from ports.donors import donor, parts

BUILDS = {"ios13": "17H35", "ios14": "18H17", "ios15": "19H422"}
# 16 的内核用 Apple TV HD（J42d，A8）同一代 tvOS 的，系统镜像用 iPad 5 的：(镜像机型, 版本, tvOS 版本, 机型文件借哪台的)
NEWER = {"ios16": ("j71s", "20H392", "20M73", "J71s")}
JAILBREAK = {"ios13": ("checkra1n",), "ios14": ("checkra1n",), "ios15": ("palera1n", "rootless")}


def ports(baseband, tested):
    """baseband：有没有基带；tested：不再标实验性的系统。"""
    table = {}
    for system, build in BUILDS.items():
        port = table[system] = {
            "default_placement": "new",
            "userland": "j96",
            "jetsam_base": "J81",                       # 同为 2048x1536 的 iPad
            "source_profiles": {"j96": donor("j96", build), "j97": donor("j97", build)},
            "derived": {"kernel": f"j96-{build}/KernelCache", "trustcache": f"j96-{build}/StaticTrustCache",
                        "fstab_dt": f"j97-{build}/DeviceTree.jsonc"},
            "exclude": ["rootfs.factorydata"],          # A7 的 12.5.8 没有这个文件
            "bootargs": "",                                                             # 不需要关签名检查
            "features": ["core", "wifi", "bluetooth", *(["baseband"] if baseband else []), *JAILBREAK[system]],
        }
        if system not in tested:
            port["experimental"] = True
    for system, (userland, build, tvos, board) in NEWER.items():                    # docs/j72/16.md
        port = table[system] = {
            "default_placement": "new",
            "userland": userland,
            "jetsam_base": board,
            "source_profiles": {
                userland: donor(userland, build), "j42d": parts("j42d", tvos, "内核"), "j97": parts("j97", "19H422", "设备树"),
                "j96": donor("j96", "19H422"),
            },
            "derived": {"kernel": f"j42d-{tvos}/KernelCache", "fstab_dt": "j97-19H422/DeviceTree.jsonc"},
            "exclude": ["rootfs.factorydata"],
            "bootargs": "",                                                             # 不需要关签名检查
            "features": ["core", "wifi", "bluetooth", *(["baseband"] if baseband else []), "palera1n", "rootless"],
        }
        if system not in tested:
            port["experimental"] = True
    return table
