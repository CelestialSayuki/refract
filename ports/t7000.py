"""A8 iPhone 能装的系统，机型差异见各机型的清单（ports/n56.py、ports/n61.py）。

13～15  iPad mini 4（J96，A8）的内核 + 屏幕相同的 A9 iPhone 的系统镜像。
16      Apple TV HD（J42d，A8）的 tvOS 16.6 内核 + iPhone 8 Plus（D21）的系统镜像；卷表取自 J97：蜂窝版，有基带卷。
"""
from ports.donors import donor, parts

BUILDS = {"ios13": "17H35", "ios14": "18H17", "ios15": "19H422"}
JAILBREAK = {"ios13": ("checkra1n",), "ios14": ("checkra1n",), "ios15": ("palera1n", "rootless"), "ios16": ("palera1n", "rootless")}


def ports(phone):
    """phone：13～15 的系统镜像取自哪台 iPhone。都还没有在本仓库里从头装过一遍，全部标实验性。"""
    table = {system: {
        "experimental": True,
        "patch_groups": ["shared", "jailbreak/checkra1n", "jailbreak/palera1n", f"system/{system}", "device/t7000", f"device/t7000/{system}"],
        "features": ["core", "wifi", "bluetooth", "baseband", *JAILBREAK[system]],
    } for system in JAILBREAK}
    for system, build in BUILDS.items():
        table[system] |= {
            "userland": phone,
            "source_profiles": {phone: donor(phone, build), "j96": donor("j96", build)},
            "derived": {"kernel": f"j96-{build}/KernelCache", "trustcache": f"{phone}-{build}/StaticTrustCache",
                        "fstab_dt": f"{phone}-{build}/DeviceTree.jsonc"},
        }
    table["ios16"] |= {
        "userland": "d21",
        "source_profiles": {"d21": donor("d21", "20H392"), "j42d": donor("j42d", "20M73"), "j96": donor("j96", "19H422")},
        "derived": {"kernel": "j42d-20M73/KernelCache", "fstab_dt": "j97-19H422/DeviceTree.jsonc"},
    }
    for system in ("ios14", "ios15", "ios16"):
        table[system]["source_profiles"]["j96_13"] = parts("j96", "17H35", "内核")
        table[system]["default_placement"] = "new"      # 覆盖 s1s2 安装还没上机验证过，默认装到空闲分区
    table["ios13"]["donors"] = {"apfs14": "projects/dualra1n-bin/apfsios14"}       # iOS 14 的 fsck + apfs.fs
    return table
