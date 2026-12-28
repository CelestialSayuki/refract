"""A7 iPad 能装的系统，机型差异见各机型的清单（ports/j72.py 等）。

内核和系统镜像都用 iPad mini 4（J96，A8）同版本的：A7 独有的驱动从 12.5.8 内核搬进来（patches/device/s5l8960x/）。
卷表取自它的蜂窝版（J97）。
"""
from ports.donors import donor, parts

BUILDS = {"ios13": "17H35", "ios14": "18H17", "ios15": "19H422"}
JAILBREAK = {"ios13": ("checkra1n",), "ios14": ("checkra1n",), "ios15": ("palera1n", "rootless")}


def ports(baseband, tested):
    """baseband：有没有基带；tested：上机验证过的系统。"""
    table = {}
    for system, build in BUILDS.items():
        port = table[system] = {
            "default_placement": "new",
            "patch_groups": ["shared", "jailbreak/checkra1n", "jailbreak/palera1n", f"system/{system}", "device/s5l8960x", f"device/s5l8960x/{system}"],
            "userland": "j96",
            "jetsam_base": "J81",                       # 同为 2048x1536 的 iPad
            "source_profiles": {"j96": donor("j96", build), "j97": donor("j97", build)},
            "derived": {"kernel": f"j96-{build}/KernelCache", "trustcache": f"j96-{build}/StaticTrustCache",
                        "fstab_dt": f"j97-{build}/DeviceTree.jsonc"},
            "exclude": ["rootfs.factorydata"],          # A7 的 12.5.8 没有这个文件
            "features": ["core", "wifi", "bluetooth", *(["baseband"] if baseband else []), *JAILBREAK[system]],
        }
        if system not in tested:
            port["experimental"] = True
        if system != "ios13":
            port["source_profiles"]["j96_13"] = parts("j96", "17H35", "内核")
    table["ios13"]["donors"] = {"apfs14": "projects/dualra1n-bin/apfsios14"}       # iOS 14 的 fsck + apfs.fs
    return table
