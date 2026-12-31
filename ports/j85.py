"""iPad mini 2 Wi-Fi 版（J85）能装的系统。键是 systems/ 下的系统名。

驱动代码仍从 J72 的 12.5.8 内核搬：两份内核的 178 个 kext 只差功放（MAX98711 / CS35L19）和触摸参数（C1F15 / C1F14），
功放 13.7 起的内核都自带，触摸参数从 J85 自己的内核取。
"""
from ports.donors import donor, parts
from ports.s5l8960x import ports

PORTS = {
    **ports(baseband=False, tested=("ios13", "ios14", "ios15", "ios16")),       # 13、14 是用户上机反馈（#164），16 同 J72
    # J96 iPadOS 15.8.8 内核 + A7 12.5.8 移植驱动 + macOS 12.6 用户态（单卷、不碰 SEP 密钥袋）
    "macos12": {
        "experimental": True,
        "default_placement": "new",
        "userland": "mac",
        "kernel_family": "ios15",
        # 开 swap 压缩器 + 扩展交换文件；不设单进程内存上限，同 macOS
        "bootargs": "amfi_get_out_of_my_way=1 cs_enforcement_disable=1 max_task_pmem=0 "
                    "IOUSBDeviceController-configuration=standardBringup kernelmanagerd=1 "
                    "ipc_control_port_options=0 vm_compressor=4",
        "volumes": {
            "mode": "independent",
            "names": {"system": "SystemMac12", "data": "DataMac12"},
            "min_slice": 3,
            "single_volume": True,
            "volume_group": False,
        },
        "data_protection": "none",
        "data_protection_modes": ["none", "encrypted"],
        "source_profiles": {
            "j96": donor("j96", "19H422"), "j97": donor("j97", "19H422"),
            "j96_13": parts("j96", "17H35", "内核"),
            "mac": {"build": "21G115", "rootfs_entry": "078-70950-018.dmg", "ipsw": "UniversalMac_12.6_21G115_Restore.ipsw"},
        },
        "derived": {"kernel": "j96-19H422/KernelCache", "fstab_dt": "j97-19H422/DeviceTree.jsonc",
                    "mac_kernel": "j274-21G115/kernel.raw"},
        "xnu_sites": "patches.device.s5l8960x.macos12.kc.xnu_sites",
        "kc_sites": "patches.system.macos12.kc.kc_sites",
        # 内核补丁的地址按 iPad Air 2 的内核写，这里换算成 J96 的；A7 的 GPU、显示驱动在 moved 里
        "kernel_reference": "j81-19H422/kernel.raw",
        "kernel_moved": "patches.device.s5l8960x.macos12.kc.moved",
        "macos_extras": ["patches.device.s5l8960x.macos12.rootfs.ipados", "patches.device.s5l8960x.macos12.rootfs.gasgauge",
                         # 窗口按钮触摸放大（开关 window_button_targets，默认开）
                         "patches.system.macos12.rootfs.winbuttons"],
        "dsc_patches": [
            "patches.system.macos12.rootfs.metal_compiler",
            "patches.system.macos12.rootfs.native_rotation",
            "patches.system.macos12.rootfs.nanozone",
            "patches.system.macos12.rootfs.jsc_jit",
            "patches.system.macos12.rootfs.lse_tramp",
            "patches.device.s5l8960x.macos12.rootfs.malloc_pages",     # A7：libmalloc 按 16 KB 用户页归还内存
        ],
        "patches": ["rootfs.set_roles", "ibss.pmu_hib_flag"],      # 后者：睡眠中断后残留的休眠标志不带进下次开机
        "refract_boot_logo": False,
        # iPad Air 2、iPad mini 4 用、这台还没试过的步骤；试过一个删一个
        "exclude": ["ibec.tz0_native", "ibec.video_rotation", "dt.speaker_safety",
                    "kc.abort_recover", "kc.agx_core_count", "kc.amfi_xml_entitlements", "kc.audio_controls", "kc.nand_format_capacities",
                    "kc.nand_internal_icon", "kc.nullfs", "kc.precise_cpu_time", "kc.spawn_disable_aslr", "kc.timer_wake_dark", "kc.trackpad_personality",
                    "kc.vm_all_cpus", "kc.volfs",
                    "rootfs.autobrightness", "rootfs.hardware_buttons", "rootfs.ios_activation", "rootfs.oscar", "rootfs.settings_app",
                    "rootfs.speaker_dsp", "rootfs.thermal", "rootfs.trim"],
        "features": ["macos"],
    },
}
