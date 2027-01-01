"""iPadOS 17.7.12（21H472）：与机型无关的部分。"""

SYSTEM = {
    "version": "ios17",
    "os_version": "17.7.12",
    "build": "21H472",
    "bootargs": "amfi_get_out_of_my_way=1 cs_enforcement_disable=1 wdt=-1",
    # xnu 22 起的 APFS 卷名是 disk1sN
    "root_device": "disk1s",
    "volumes": {
        "mode": "independent",
        "names": {"system": "System17", "data": "Data17"},
        "min_slice": 3,
        "recreate_data": True,
        "preboot": True,
    },
    "system_policy": {"jailbreak_layout": "rootless", "bootstrap_storage": "data", "root_readonly": True},
    "jailbreak_mode": "rootless",
    "jailbreak_modes": ["rootless", "rootful"],
    "implemented_jailbreak_modes": ["rootless", "rootful"],
    "jailbreak_layout_features": {"rootless": ["rootless"], "rootful": ["rootful"]},
    "data_protection": "encrypted",
    "data_protection_modes": ["none", "encrypted"],
    "full_trustcache": True,
    "trustcache_builder": "patches.system.ios16.rootfs.trustcache",
}
