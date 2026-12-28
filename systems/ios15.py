"""iOS 15.8.8（19H422）：与机型无关的部分。"""

SYSTEM = {
    "version": "ios15",
    "os_version": "15.8.8",
    "build": "19H422",
    "bootargs": "amfi_get_out_of_my_way=1 cs_enforcement_disable=1 wdt=-1",
    "volumes": {
        "mode": "independent",
        "names": {"system": "System15", "data": "Data15"},
        "min_slice": 3,
        "allow_duplicate_roles": True,
    },
    "system_policy": {"mode": "livefs", "ssv": "bypass",
                      "root_readonly": True, "snapshot_policy": "none",
                      "jailbreak_layout": "rootless", "bootstrap_storage": "data"},
    "jailbreak_mode": "rootless",
    "jailbreak_modes": ["rootless", "rootful"],
    "implemented_jailbreak_modes": ["rootless", "rootful"],
    "jailbreak_layout_features": {"rootless": ["rootless"], "rootful": ["rootful"]},
    "data_protection": "encrypted",
    "data_protection_modes": ["none", "encrypted"],
    "full_trustcache": True,
    "trustcache_builder": "patches.shared.rootfs.trustcache",
    # 插进通用流程的步骤：System 不封存（livefs），写入前要核对卷身份和启动组件
    "hooks": "patches.system.ios15.rootfs.system_policy",
}
