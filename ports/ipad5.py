"""iPad5,x 能装的系统里 iPad Air 2（t7001.py）和 iPad mini 4（t7000_ipad.py）相同的部分。
键是 systems/ 下的系统名；原机由 devices/ 下各机型提供。"""


def ports(board, **differences):
    """board：机型代号。同一颗芯片的两个机型内核是同一份，设备树和 iPadOS 里的机型文件按机型取。
    differences：macos12 项里随芯片不同的键（agx_sites 必须给）。"""
    return {
        # 原机 iPadOS 15.8.8 内核 + macOS 12.6 用户态
        "macos12": {
            "experimental": True,
            "userland": "mac",
            "kernel_family": "ios15",
            "derived": {"kernel": f"{board}-19H422/KernelCache",
                        f"{board}_dt": f"{board}-19H422/DeviceTree",
                        "mac_kernel": "j274-21G115/kernel.raw"},
            "source_profiles": {
                "mac": {"build": "21G115", "rootfs_entry": "078-70950-018.dmg",
                        "ipsw": "UniversalMac_12.6_21G115_Restore.ipsw"},
            },
            "xnu_sites": "patches.system.macos12.kc.xnu_sites",
            "kc_sites": "patches.system.macos12.kc.kc_sites",
            "gpu_source": board,
            "macos_extras": ["patches.system.macos12.rootfs.ipados",
                             "patches.system.macos12.rootfs.oscar",
                             "patches.system.macos12.rootfs.ios_activation",
                             # 低电量开机后放开 CPU 降频（否则一直 396 MHz）
                             "patches.system.macos12.rootfs.cpu_limit",
                             # 亮度下限
                             "patches.system.macos12.rootfs.autobrightness",
                             # Home 键与电源键代理
                             "patches.system.macos12.rootfs.hardware_buttons",
                             # 窗口按钮触摸放大：前台窗口关闭/最小化/缩放按钮位置发给触摸插件
                             "patches.system.macos12.rootfs.winbuttons",
                             # Refract.app：在 iPad 上改上面这些代理的偏好，停用后台服务
                             "patches.system.macos12.rootfs.settings_app",
                             # iPad Apps.app：装没有加密的 iPad 应用
                             "patches.system.macos12.rootfs.ipad_apps",
                             # iPad 应用的 OpenGL ES
                             "patches.system.macos12.rootfs.ipad_gles"],
            "dsc_patches": ["patches.system.macos12.rootfs.metal_compiler",
                            "patches.system.macos12.rootfs.native_rotation",
                            "patches.system.macos12.rootfs.nanozone",
                            "patches.system.macos12.rootfs.jsc_jit",
                            # OpenGL 走 GPU：Photo Booth 拍照、录像和 QuickTime 录像以前会卡死 GPU 固件，现在不会（见 docs/j81/macos12.md
                            # 的 OpenGL 一节）。要退回软件渲染（慢，占 CPU），把下面这行注释掉，删掉构建目录里的
                            # macos-userland.json 再构建
                            "patches.system.macos12.rootfs.gl_renderer",
                            # 放最后：在其他补丁打完的缓存上找 LSE/CAS/FP16 指令并换成原生跳板
                            "patches.system.macos12.rootfs.lse_tramp"],
            "patches": ["rootfs.set_roles", "ibss.pmu_hib_flag", "ibec.logo_size"],
            "features": ["macos"],
            **differences,
        },
    }
