"""N61 能装的系统：每个系统用哪些 donor、选哪些补丁、默认装哪些功能。

donor 来源（source_profiles）按设备名命名：n66 = iPhone 6s Plus，j96 = iPad mini 4，
j42d = Apple TV HD（A8，tvOS 16.6 内核），d21 = iPhone 8 Plus（内核驱动施主）。
用户态 donor 用 d20（iPhone 8，4.7" 750×1334，与 iPhone 6 逐像素一致）。

⚠ 覆盖同名 patch 时注意 core/patch.py 的注册顺序：_REGISTRY 先按
   (layer, 文件名) 排序，再按 id 去重（后者胜）。所以 n61 覆盖文件的**文件名**
   必须排在对应的 n56 文件之后（如 n61_model_files.py > n56_model_files.py；
   同名文件则天然靠后，因为 n61 组在后面加载）。
"""

PORTS = {
    # tvOS 16.6 J42d 内核 + D21 驱动移植 + D20（iPhone 8）16.7.16 用户态
    "ios16": {
        "patch_groups": ["n56/shared", "n56/ios16", "n61/ios16"],
        "workdir": "build/n61-ios16-20H392/current",
        "derived_root": "ipsw/cache/derived/ios16-20H392",
        "input_builder": "patches.n61.ios16.inputs",
        "trustcache_builder": "patches.n56.ios16.impl.trustcache",
        "source_profiles": {
            # 设备树底料与 15 共用（N61 原生 + N66 文件系统节点）
            "n66": {"build": "19H422", "ipsw": "iPhone_5.5_15.8.8_19H422_Restore.ipsw"},
            "j96": {"build": "19H422", "ipsw": "iPad_64bit_TouchID_15.8.8_19H422_Restore.ipsw"},
            "j42d": {"build": "20M73", "rootfs_entry": "096-56462-077.dmg",
                     "ipsw": "AppleTV5,3_16.6_20M73_Restore.ipsw"},
            "d21": {"build": "20H392", "ipsw": "iPhone_5.5_P3_16.7.16_20H392_Restore.ipsw"},
            "d20": {"build": "20H392", "ipsw": "iPhone_4.7_P3_16.7.16_20H392_Restore.ipsw"},
        },
        "derived": {
            "j42d_kernel": "../ios16-20M73/j42d/KernelCache",
            "j42d_raw": "../ios16-20M73/j42d/kernel.raw",
            "n61_dt": "../ios15-19H422/n61/DeviceTree.jsonc",
            "n66_dt": "../ios15-19H422/n66/DeviceTree.jsonc",
        },
        "kernel_ref": "j42d_kernel",
        "bases": {"dt": "dt.base", "kc": "kc.j42d_clean"},
        "patches": [],
        "exclude": [],
        # 个别 KC 步骤换成 N61 专属实现
        "kc_impl": {
            "touch_personality": "patches.n61.ios16.impl.kc.touch_personality",
            "wlan_4345": "patches.n61.ios16.impl.kc.wlan_4345",
        },
        # 机型值已落实：thermal（类名 tmc29ddb… / 产品 0x43a35 / b.ne / 2 个滤波字）、
        # AVGestalt（_devices 名字换 N61）、Wi-Fi（tempranillo）、触控、蓝牙、输入。
        # 仍待定（这些模块的 READY_MODELS 还不含 N61，dyld cache 阶段会跳过并告警）：
        #   telephony：product 枚举（N56 是 0x11）、DIAG HSIC 位置（N56 是 0x4100000）
        #   motion：provider/caps 表项与硬件枚举（N56 是 0x34）
        #   camera/avgestalt 能力位：iPhone 6 无 OIS，需按 N61 原生表核
        "features": ["core", "ans", "sep", "chestnut", "touch", "charging", "usb", "baseband", "wifi",
                     "audio", "vibration", "nfc", "camera", "als", "motion", "touchid", "gpu", "bluetooth",
                     "palera1n", "rootless"],
    },
}
