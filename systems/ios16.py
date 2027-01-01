"""iOS 16.7.16（20H392）：与机型无关的部分。"""

SYSTEM = {
    "version": "ios16",
    "os_version": "16.7.16",
    "build": "20H392",
    "bootargs": "",
    # xnu 22 的 APFS 卷名是 disk1sN
    "root_device": "disk1s",
    "volumes": {
        "mode": "independent",
        "names": {"system": "System16", "data": "Data16"},
        "min_slice": 3,
        "recreate_data": True,
        "preboot": True,                # cryptex 放进系统自己的 Preboot 卷（容器里已有 Preboot 的机型除外）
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
