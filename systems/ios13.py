"""iOS 13.7（17H35）：与机型无关的部分。"""

SYSTEM = {
    "version": "ios13",
    "os_version": "13.7",
    "build": "17H35",
    "bootargs": "amfi_get_out_of_my_way=1 cs_enforcement_disable=1 wdt=-1",
    "volumes": {"mode": "independent", "allow_duplicate_roles": True},
    "data_protection": "encrypted",
    "data_protection_modes": ["none", "encrypted"],
    "full_trustcache": True,
    "trustcache_builder": "patches.shared.rootfs.trustcache",
}
