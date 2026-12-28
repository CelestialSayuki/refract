"""iOS 14.8（18H17）：与机型无关的部分。"""

SYSTEM = {
    "version": "ios14",
    "os_version": "14.8",
    "build": "18H17",
    "bootargs": "amfi_get_out_of_my_way=1 cs_enforcement_disable=1 wdt=-1",
    "volumes": {
        "mode": "independent",
        "names": {"system": "System14", "data": "Data14"},
        "min_slice": 3,
        "allow_duplicate_roles": True,
    },
    "data_protection": "encrypted",
    "data_protection_modes": ["none", "encrypted"],
    "full_trustcache": True,
    "trustcache_builder": "patches.shared.rootfs.trustcache",
}
