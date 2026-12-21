"""J81 能装的系统。键是 systems/ 下的系统名；原机 j81 由 devices/j81.py 提供。"""

PORTS = {
    # 原机 iPadOS 15.8.8 内核 + macOS 12.6 用户态
    "macos12": {
        "patch_groups": ["shared", "system/macos12", "device/j81", "device/t7001/macos12"],
        "userland": "mac",
        "kernel_family": "ios15",
        "input_builder": "patches.device.t7001.macos12.inputs",
        "derived": {"j81_kernel": "extracted/j81ap_ios15/kernelcache.release.ipad5b",
                    "j81_dt": "extracted/j81ap_ios15/DeviceTree.j81ap.im4p",
                    "mac_kernel": "extracted/mac_21G115/kernelcache.release.mac13g.raw"},
        "kernel_ref": "j81_kernel",
        "source_profiles": {
            "mac": {"build": "21G115", "rootfs_entry": "078-70950-018.dmg",
                    "ipsw": "UniversalMac_12.6_21G115_Restore.ipsw"},
        },
        "xnu_sites": "patches.device.t7001.macos12.impl.kc.xnu_sites",
        "gpu_source": "j81",
        "macos_extras": ["patches.device.t7001.macos12.impl.rootfs.ipados",
                         "patches.device.t7001.macos12.impl.rootfs.oscar",
                         "patches.device.t7001.macos12.impl.rootfs.ios_activation",
                         # 温控：iPadOS 的 thermalmonitord（开关 ios_thermalmonitord，j81 已开启；关时或依赖不全时不产出，用 macOS 原版）
                         "patches.device.t7001.macos12.impl.rootfs.thermal"],
        "dsc_patches": ["patches.device.t7001.macos12.impl.rootfs.metal_compiler",
                        "patches.device.t7001.macos12.impl.rootfs.native_rotation",
                        "patches.device.t7001.macos12.impl.rootfs.nanozone",
                        # OpenGL 走 GPU：libGFXShared 读不到 IOGLBundleName 时用 AppleMetalOpenGLRenderer（跳板占全零区，排在 lse_tramp 前）
                        "patches.device.t7001.macos12.impl.rootfs.gl_renderer",
                        # 放最后：在其他补丁打完的缓存上找 LSE/CAS/FP16 指令并换成原生跳板
                        "patches.device.t7001.macos12.impl.rootfs.lse_tramp"],
        "bases": {"dt": "dt.base", "kc": "kc.j81_clean"},
        "patches": ["rootfs.set_roles", "ibss.pmu_hib_flag"],
        # 15.8.8 T7000 内核不建 commpage 文本页（pmap_create_sharedpages 文本出参恒 0），PFZ 无处可放
        "exclude": ["kc.macos_pfz"],
        # 温控：用 iPadOS 15.8.8 自带 J81 模型的 thermalmonitord（未上机验证；目前缺 Celestial 等三个框架，实际不装；关：改 False 重装 rootfs）
        "ios_thermalmonitord": True,
        "features": ["macos"],
    },
}
