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
                             # 温控：iPadOS 的 thermalmonitord（开关 ios_thermalmonitord，已开启；关时或依赖不全时不产出，用 macOS 原版）
                             "patches.system.macos12.rootfs.thermal",
                             # 低电量开机后放开 CPU 降频（否则一直 396 MHz）
                             "patches.system.macos12.rootfs.cpu_limit",
                             # 亮度下限 / 自动亮度代理（开关 brightness_floor 默认开、auto_brightness 默认关）
                             "patches.system.macos12.rootfs.autobrightness",
                             # Home 键与电源键代理（开关 hardware_buttons 默认开）
                             "patches.system.macos12.rootfs.hardware_buttons",
                             # 窗口按钮触摸放大：前台窗口关闭/最小化/缩放按钮位置发给触摸插件（开关 window_button_targets，默认开）
                             "patches.system.macos12.rootfs.winbuttons",
                             # Refract.app：在 iPad 上改上面这些代理的偏好（开关 settings_app，默认开）
                             "patches.system.macos12.rootfs.settings_app"],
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
            # 可选的精简后台服务与外观默认值（rootfs.trim）：默认全关，保留完整系统。按系统打开：网页「系统设置」或
            # slots set <编号> --setting trim_find_my=true；关回去时原版配置与偏好会恢复（见 docs/j81/macos12.md"精简后台服务"）
            "trim_software_update": False,          # 关自动检查/下载/安装更新（只支持 21G115），停更新通知代理
            "trim_find_my": False,                  # 停查找我的 Mac（findmydeviced、FindMyMacd 及其用户代理）
            "trim_classroom_screentime": False,     # 停 studentd、ScreenTimeAgent、UsageTrackingAgent
            "trim_tips_gamecenter": False,          # 停 tipsd、gamed
            "trim_spotlight_content": False,        # Spotlight 不索引 /Users（隐私排除），App 照常能搜
            "trim_siri_suggestions": False,         # 停 Siri 代理与建议/知识类后台服务，新用户 Siri 默认关
            "trim_analytics_submission": False,     # 不自动提交诊断与分析数据
            "visual_defaults": False,              # 不换墙纸：保留系统默认的动态墙纸
            "reduce_transparency": False,          # 不开"减少透明度"：保留 Dock/菜单栏毛玻璃
            # 温控：用 iPadOS 15.8.8 自带本机型模型的 thermalmonitord（未上机验证；目前缺 Celestial 等三个框架，实际不装；关：改 False 重装 rootfs）
            "ios_thermalmonitord": True,
            "features": ["macos"],
            **differences,
        },
    }
