"""A7 iPad 能装的系统，机型差异见各机型的清单（ports/j72.py 等）。

13～15 的内核和系统镜像都用 iPad mini 4（J96，A8）同版本的：A7 独有的驱动从 12.5.8 内核搬进来（patches/device/s5l8960x/）。
卷表取自它的蜂窝版（J97）。
"""
from ports.donors import donor, parts
from systems.macos12 import DSC_PATCHES, LSE_TRAMP

BUILDS = {"ios13": "17H35", "ios14": "18H17", "ios15": "19H422"}
# 16、17 的内核用 Apple TV HD（J42d，A8）同一代 tvOS 的，系统镜像用 iPad 5 / 6 的：(镜像机型, 版本, tvOS 版本, 机型文件借哪台的)
NEWER = {"ios16": ("j71s", "20H392", "20M73", "J71s"), "ios17": ("j71b", "21H472", "21M80", "J71b")}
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
            "features": ["core", "wifi", "bluetooth", *(["baseband"] if baseband else []), *JAILBREAK[system]],
        }
        if system not in tested:
            port["experimental"] = True
    for system, (userland, build, tvos, board) in NEWER.items():                    # docs/j72/16.md、17.md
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
            "features": ["core", "wifi", "bluetooth", *(["baseband"] if baseband else []), "palera1n", "rootless"],
        }
        if system not in tested:
            port["experimental"] = True
    if baseband:                                                                   # 17 的基带整套搬自 16.7.16
        table["ios17"]["source_profiles"]["j71s"] = donor("j71s", NEWER["ios16"][1])
    return table


def macos12():
    """iPad mini 2（J85、J86）共用。J96 的 15.8.8 内核、原机 A7 驱动、macOS 12.6。"""
    return {
        "experimental": True,
        "default_placement": "new",
        "userland": "mac",
        # 12.5.8 ramdisk 的 APFS 不支持 FSIOC_FIRMLINK_CTL。随 System 镜像写入，含 A7 缺的 Hardware 卷挂载点。
        "firmlinks_in_image": True,
        "extra_firmlinks": ("System/Volumes/Hardware",),
        "kernel_family": "ios15",
        "source_profiles": {
            "j96": donor("j96", "19H422"), "j97": donor("j97", "19H422"),
            "j96_13": parts("j96", "17H35", "内核"),
            "mac": {"build": "21G115", "rootfs_entry": "078-70950-018.dmg", "ipsw": "UniversalMac_12.6_21G115_Restore.ipsw"},
        },
        "derived": {"kernel": "j96-19H422/KernelCache", "fstab_dt": "j97-19H422/DeviceTree.jsonc",
                    "mac_kernel": "j274-21G115/kernel.raw"},
        "xnu_sites": "patches.device.s5l8960x.macos12.kc.xnu_sites",
        "kc_sites": "patches.system.macos12.kc.kc_sites",
        # 内核补丁的地址按 iPad Air 2 的内核写，这里换算成 J96 的；A7 的 GPU、显示驱动在 moved 里
        "kernel_reference": "j81-19H422/kernel.raw",
        "kernel_moved": "patches.device.s5l8960x.macos12.kc.moved",
        # A7：libmalloc 按 16 KB 用户页归还内存
        "dsc_patches": [*DSC_PATCHES, LSE_TRAMP, "patches.device.s5l8960x.macos12.rootfs.malloc_pages"],
        "patches": ["rootfs.set_roles", "ibss.pmu_hib_flag"],      # 后者：睡眠中断后残留的休眠标志不带进下次开机
        "refract_boot_logo": False,
        # 通用的步骤默认都带；这里只排除跟硬件有关、A7 上还没做的：iBEC 是 12.5.8 的，功放不是 MAX98721，
        # 运动协处理器是 M7，iPadOS 15 的激活没在 A7 的 SEP 上试过
        "exclude": ["ibec.tz0_native", "ibec.video_rotation", "dt.speaker_safety", "kc.audio_controls", "rootfs.speaker_dsp",
                    "rootfs.oscar", "rootfs.ios_activation"],
        "features": ["macos"],
    }
