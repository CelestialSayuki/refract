"""补丁由哪些步骤组成。

代码里每个 Patch 子类是一个步骤；这里按用途把步骤收成补丁，列表、--patches、--exclude 都认补丁名。
执行仍按步骤原来的先后：各步骤在内核里依次占用空闲区，换了顺序布局就变。没列出的步骤自成一个补丁。
补丁名和某个步骤同名时，--patches / --exclude 里指那个步骤。
"""

# 补丁: (说明, 步骤)
IOS = {
    "dt.device": ("设备树", "base platform compatible external_display boot_volumes rootful_data pcie"),
    # 内核
    "kc.core": ("内核底子和必要的小改：选卷、腾空间、扩容、未加密 Data、判空等",
                "base kernel64patcher boot_volumes strip launch_constraints art_wait apfs_unenc pmu_null usb_device "
                "root_auth ssv_livefs"),
    "kc.drivers": ("驱动：从原机和 15.8.8 整批搬入（充电、电源、面板、触摸、音频、相机、运动协处理器、NFC、指纹等）、闪存",
                   "native_drivers rtbuddy_legacy touch_personality touchid pmu"),
    "kc.emul": ("补指令：LSE、LDAPR 等由内核模拟", "lse_emul"),
    "kc.sep": ("旧 SEP 协议桥", "legacy_sep sks_rpc sks_data sep_credential"),
    "kc.sandbox": ("沙盒换成 iOS 版", "sandbox sandbox_builtin sandbox_protobox sandbox_platform sandbox_collection"),
    "kc.wifi": ("Wi-Fi", "wifi"),
    "kc.baseband": ("基带", "hsic_ready"),
    "kc.jailbreak": ("越狱", "checkra1n palera1n paleinfo_runtime"),
    # 用户态
    "rootfs.system": ("写系统、共享缓存、launchd 任务、收尾",
                      "base_stream dyld_cache launchd_cache kernelcache mount_volumes image4 page_size finish set_roles"),
    "rootfs.keys": ("密钥袋、密码类型", "keybag_own passcode_type"),
    "rootfs.activate": ("激活", "apticket activation"),
    "rootfs.model": ("机型文件、A8 部件、内存上限和温控", "model_files a8_parts jetsam thermal wallpaper"),
    "rootfs.wifi": ("Wi-Fi/蓝牙固件", "wifi_firmware"),
    "rootfs.bluetooth": ("蓝牙", "bluetooth"),
    "rootfs.baseband": ("基带", "baseband_firmware baseband_product baseband_stack factorydata"),
    "rootfs.motion": ("运动数据", "motion oscar aop_firmware"),
    "rootfs.camera": ("相机", "camera"),
    "rootfs.photos": ("照片", "photos"),
    "rootfs.speaker": ("扬声器和马达", "speaker actuator"),
    "rootfs.battery": ("电池健康度", "battery_health"),
    "rootfs.blur": ("毛玻璃低画质", "blur_quality"),
    "rootfs.video": ("视频编解码", "media venc"),
    "rootfs.jailbreak": ("越狱环境", "checkra1n_bootstrap paleinfo rootless_bootstrap rootful_bootstrap show_apps tweaks tweaks_rootful"),
    # 苹果自己的 bug，不修系统也能用
    "apple.bugs": ("苹果 bug：备份空记录、首个免费签名 App、iCloud 登录页文案、储存空间名称、网页调试服务、按下时扫 App 资源库",
                   "backupd_empty_snapshot installd_empty_containers cdp_strings storage_app_name web_inspector library_icon_scan"),
}
MACOS = {
    "dt.device": ("设备树", "base platform compatible boot_volumes bluetooth_uart backlight_force_control soc_identity speaker_safety memory_thresholds"),
    # 内核
    "kc.core": ("内核底子和必要的小改：系统卷可写、VM 卷、挂载、JIT 与签名查询、USB 限制、CPU 分账等",
                "base syscalls gethostuuid_open iopolicy_darwin_bg task_role root_auth root_rw apfs_unenc amfi_xml_entitlements spawn_disable_aslr "
                "apfs_vm_role mount_policy nand_format_capacities amfi_map_jit multiple_jit jit_sharing amfi_trustcache_query "
                "usb_unrestricted precise_cpu_time anon_exec art_wait"),
    "kc.drivers": ("驱动：搬入 macOS 的 HID、Sandbox 等，IOSurface 改名，显示模式表，Wi-Fi",
                   "kextport iosurface adbe_digital_modes wlan trackpad_bt"),
    "kc.emul": ("补指令：LSE、CAS、RCPC2、PAC、FP16 等由内核模拟，arm64e 程序可直接运行", "lse_emul arm64e_exec"),
    "kc.audio": ("音频：音量控制，隐藏通话通路", "audio_controls audio_private"),
    "kc.mac_identity": ("Mac 样式的机型和图标",
                        "agx_core_count hw_model_identifier kext_collection_type nand_internal_icon"),
    "kc.more_swap": ("扩大交换空间", "swap_files"),
    # 用户态
    "rootfs.system": ("写系统、指令改写、Data、收尾", "base_stream userland data_volume finish set_roles"),
    "rootfs.controls": ("亮度、按键、窗口按钮和 Refract.app",
                        "autobrightness hardware_buttons winbuttons settings_app ipad_apps ipad_gles"),
    "rootfs.model": ("内存上限和电量计", "jetsam gasgauge"),
}
TABLES = {"core": IOS, "macos": MACOS}


def table(target):
    """{补丁名: (说明, 步骤 id 列表)}；没有分组的系统为空。"""
    from core.target import fixed_feature
    return {name: (note, [f"{name.split('.')[0]}.{step}" for step in steps.split()])
            for name, (note, steps) in TABLES.get(fixed_feature(target.get("features", ())), {}).items()}
