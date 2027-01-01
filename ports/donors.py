"""清单里 source_profiles 用的施主镜像。

机型：j96 / j97 = iPad mini 4（Wi-Fi 版 / 蜂窝版），n66 = iPhone 6s Plus，n71 = iPhone 6s，j42d = Apple TV HD，d21 = iPhone 8 Plus，
j71s = iPad 5，j71b = iPad 6。
IPSW 文件名按机型和版本从 ipsw_sources.py 查；系统镜像在 IPSW 里的文件名写在这里，没核对过的写 device_class，用时从清单文件里找。
"""
from ports.ipsw_sources import ipsw_for

ROOTFS = {
    ("j96", "17H35"): {"rootfs_entry": "038-68261-036.dmg"},
    ("j96", "18H17"): {"rootfs_entry": "018-61977-016.dmg"},
    ("j96", "19H422"): {"rootfs_entry": "098-68727-067.dmg"},
    ("n66", "17H35"): {"rootfs_entry": "038-68134-036.dmg"},
    ("n66", "18H17"): {"rootfs_entry": "018-62019-016.dmg"},
    ("n66", "19H422"): {"rootfs_entry": "098-68819-067.dmg"},
    ("n71", "17H35"): {"rootfs_entry": "038-69187-036.dmg"},
    ("n71", "18H17"): {"device_class": "n71ap"},
    ("n71", "19H422"): {"device_class": "n71ap"},
    ("j42d", "20M73"): {"rootfs_entry": "096-56462-077.dmg"},
    ("j71s", "20H392"): {"images": {"os": "087-86634-044.dmg", "cryptex_os": "087-86624-047.dmg", "cryptex_app": "087-86715-047.dmg"}},
    ("j71b", "21H472"): {"images": {"os": "044-75473-046.dmg", "cryptex_os": "044-75414-046.dmg", "cryptex_app": "044-75188-047.dmg"}},
    ("d21", "20H392"): {"images": {"os": "087-86694-044.dmg", "cryptex_os": "087-86588-047.dmg", "cryptex_app": "087-86715-047.dmg"}},
}


def donor(board, build):
    return {"build": build, "ipsw": ipsw_for(board, build), **ROOTFS.get((board, build), {})}


def parts(board, build, what):
    """只从 IPSW 里取 what，不用整个系统镜像。"""
    return {"build": build, "ipsw": ipsw_for(board, build), "parts": what}
