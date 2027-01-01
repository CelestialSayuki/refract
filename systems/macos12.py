"""macOS 12.6（21G115）用户态：与机型无关的部分。

内核与启动链借 iOS（由 ports 的 kernel_family 指定）；用户态是 Apple Silicon 的 arm64e，
在无 PAC 的核心上先经 patches/lib/userland/arm64e 改写。
"""

# 共享缓存的补丁，各机型都打；清单里按顺序拼成 dsc_patches
DSC_PATCHES = [f"patches.system.macos12.rootfs.{name}" for name in ("metal_compiler", "native_rotation", "nanozone", "jsc_jit")]
# 排在别的系统层补丁后面：在打完的缓存上找 LSE/CAS/FP16 指令并换成原生跳板
LSE_TRAMP = "patches.system.macos12.rootfs.lse_tramp"

SYSTEM = {
    "version": "macos12",
    "os_version": "12.6",
    "build": "21G115",
    # IOUSBDeviceController-configuration：iOS 由 restored_external/系统服务配置 USB 设备，macOS 用户态没有；
    # 让内核按自带的 standardBringup（只有 usbmux 接口）自行配置，主机经 iproxy 连 sshd
    # kernelmanagerd=1：非 fileset 内核的 hw.use_kernelmanagerd 取这个 boot-arg；为 1 时 launchd 才加载 kernelmanagerd，
    # IOKit 的 KextManager 查询才走它（磁盘图标按 bundle id 找 IOStorageFamily.kext，见 kernelmanagerd.py）
    # ipc_control_port_options=0：默认 0x9a 会让第三方程序（Firefox 等）因 mach 端口 pinned/immovable 被 EXC_GUARD 杀掉
    # vm_compressor=4：带 swap 的压缩器（默认 iOS 的无 swap 模式，内存涨起来整机冻死），交换文件前缀见 firstboot.py
    # 不带 wdt=-1：保留硬件看门狗，内核卡死时自动复位，不再无限挂着
    # max_task_pmem=0：不设单进程内存上限，同 macOS（设备树里带着 iPadOS 的值，要写明 0 才能盖掉）
    "bootargs": "amfi_get_out_of_my_way=1 cs_enforcement_disable=1 max_task_pmem=0 "
                "IOUSBDeviceController-configuration=standardBringup kernelmanagerd=1 "
                "ipc_control_port_options=0 vm_compressor=4",
    # 系统记录里存了自定义 boot-args 时（slots set --bootargs / GUI），自定义值整体替换上面的默认值；
    # 下面这些缺了系统就起不来或关键功能失效，合并时自动补上（键已出现、值不同则保留用户的值并警告）。
    # 合并由 core.target.merge_bootargs 做，见 refract.py make_flow。
    "bootargs_required": ["amfi_get_out_of_my_way=1", "cs_enforcement_disable=1",
                          "IOUSBDeviceController-configuration=standardBringup", "kernelmanagerd=1",
                          "ipc_control_port_options=0", "vm_compressor=4"],
    # 启动 KC 的 APFS 用 macOS 层级（Scheme 合成整盘，见 kc/apfs_container_scheme.py），卷名 disk1sN
    "root_device": "disk1s",
    "volumes": {
        "mode": "independent",
        "names": {"system": "SystemMac12", "data": "DataMac12"},
        "min_slice": 3,
        # System/Data 组成 macOS 卷组：Data 由开机时的 apfs_boot_util 挂到 /System/Volumes/Data，firmlink 生效
        "volume_group": True,
    },
    "system_policy": {"mode": "livefs", "ssv": "bypass", "root_readonly": False,
                      "snapshot_policy": "none", "jailbreak_layout": "rootless", "bootstrap_storage": "data"},
    "jailbreak_mode": "rootless",
    "data_protection": "encrypted",
    "data_protection_modes": ["encrypted"],
    "full_trustcache": True,
    "trustcache_builder": "patches.system.macos12.rootfs.trustcache",
}
