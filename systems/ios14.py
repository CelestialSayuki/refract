"""iOS 14.8（18H17）：与机型无关的部分。"""

SYSTEM = {
    "version": "ios14",
    "os_version": "14.8",
    "build": "18H17",
    "bootargs": "",
    "volumes": {
        "mode": "independent",
        "names": {"system": "System14", "data": "Data14"},
        "min_slice": 3,
    },
    "data_protection": "encrypted",
    "data_protection_modes": ["none", "encrypted"],
    "full_trustcache": True,
    "trustcache_builder": "patches.shared.rootfs.trustcache",
}
