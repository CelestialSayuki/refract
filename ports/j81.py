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
                         # 精简后台服务与外观默认值（下面的 trim_* / visual_defaults；层里没有 Mach-O，cdhashes 为空）
                         "patches.device.t7001.macos12.impl.rootfs.trim",
                         # 温控：iPadOS 的 thermalmonitord（开关 ios_thermalmonitord，j81 已开启；关时或依赖不全时不产出，用 macOS 原版）
                         "patches.device.t7001.macos12.impl.rootfs.thermal",
                         # 亮度下限 / 自动亮度代理（开关 brightness_floor 默认开、auto_brightness 默认关）
                         "patches.device.t7001.macos12.impl.rootfs.autobrightness",
                         # Home 键与电源键代理（开关 hardware_buttons 默认开）
                         "patches.device.t7001.macos12.impl.rootfs.homed",
                         # 窗口按钮触摸放大：前台窗口关闭/最小化/缩放按钮位置发给触摸插件（开关 window_button_targets，默认开）
                         "patches.device.t7001.macos12.impl.rootfs.winbuttons",
                         # Refract.app：在 iPad 上改上面这些代理的偏好（开关 settings_app，默认开）
                         "patches.device.t7001.macos12.impl.rootfs.settings_app"],
        "dsc_patches": ["patches.device.t7001.macos12.impl.rootfs.metal_compiler",
                        "patches.device.t7001.macos12.impl.rootfs.native_rotation",
                        "patches.device.t7001.macos12.impl.rootfs.nanozone",
                        "patches.device.t7001.macos12.impl.rootfs.jsc_jit",
                        # OpenGL 走 GPU（gl_renderer）默认不打：上机实测 GL-on-Metal 在 Photo Booth 拍照、QuickTime 录像时
                        # 卡死 GPU 固件（firmware-detected lockup → 进程被内核拉黑终止）。不打时 OpenGL 用软件渲染，慢但稳定。
                        # 要试 GPU 渲染时把下面这行取消注释再构建
                        # "patches.device.t7001.macos12.impl.rootfs.gl_renderer",
                        # 放最后：在其他补丁打完的缓存上找 LSE/CAS/FP16 指令并换成原生跳板
                        "patches.device.t7001.macos12.impl.rootfs.lse_tramp"],
        "bases": {"dt": "dt.base", "kc": "kc.j81_clean"},
        "patches": ["rootfs.set_roles", "ibss.pmu_hib_flag"],
        # 15.8.8 T7000 内核不建 commpage 文本页（pmap_create_sharedpages 文本出参恒 0），PFZ 无处可放
        "exclude": ["kc.macos_pfz"],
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
        # 温控：用 iPadOS 15.8.8 自带 J81 模型的 thermalmonitord（未上机验证；目前缺 Celestial 等三个框架，实际不装；关：改 False 重装 rootfs）
        "ios_thermalmonitord": True,
        "features": ["macos"],
    },
}
