"""A7 iPad（S5L8960X）机型共用的部分；各机型只写自己的差别（devices/j71.py、j72.py、j85.py、j86.py）。

native  原机最后一个官方系统 iOS 12.5.8（16H88）。s1/s2 上的就是它；iBSS/iBEC、SEP 固件、开机 logo 与 donor 快照都从这里取。
        各机型同一份 IPSW、同一个系统镜像。内核文件 J71、J72 是 ipad4，J85、J86 是 ipad4b。
slices  原机分区：系统、数据。12.5.8 没有单独的基带数据卷（J72、J85 实机核对过，J71 照写）。
"""


def ipad(board, *, name, product, product_id, cl_platform, touch, amp, baseband=None, audio_product=None, accept_builds=()):
    """board：机型代号（j72）；product_id：设备树 /product 的 product-id；cl_platform：CoreLocation 的硬件枚举；
    baseband：基带固件目录名，没有基带不写；accept_builds：原机停在别的 12.5.x、实机核对过能用的 build；
    audio_product：VirtualAudio 的机型编号 {系统: 编号}，只有新系统删了设置、要接到 J71 上的机型写（rootfs.speaker）。"""
    files = board.upper()
    return {
        "id": board,
        "name": name,
        "soc": "s5l8960x",
        "soc_name": "Apple A7",
        "cpu_cores": 2,
        "bluetooth_uart": "uart1",
        "gpu": {"personality": "AGXG3_B0", "cores": 4},      # 内核 AGX 驱动的匹配项名；PowerVR G6430 是 4 核
        "display": "com.apple.driver.AppleH6ADBE0",      # 带 AppleMobileADBE0 的 kext
        "kernel_chip": "s5l8960x",      # 内核版本串里的芯片名：原机 12.5.8 官方写 S5L8960X（13 的内核底子是 A8 的 T7000）
        "model": f"{board}ap",
        "product": product,
        "product_id": product_id,
        **({"cl_platform": cl_platform} if cl_platform is not None else {}),
        "pmu": "d2089",
        "touch": touch,
        "codec": "cs42l81",
        "amp": amp,
        **({"audio_product": audio_product} if audio_product else {}),
        "charger": "k48",
        **({"baseband": baseband} if baseband else {}),
        "memory": {"base": 0x800000000, "size": 0x40000000},

        "native": {
            "version": "12",
            "profile": board,
            "build": "16H88",
            "accept_builds": tuple(accept_builds),
            "ipsw": "iPad_64bit_12.5.8_16H88_Restore.ipsw",
            "rootfs_entry": "038-87004-062.dmg",
        },
        "slices": {"system": 1, "data": 2},
        # 覆盖 s1 前要快照下来的原机文件。J72 实机 s1 上都在，J71、J85 在 12.5.8 镜像里核对过；
        # A7 没有 System/Library/Caches/com.apple.factorydata（A8 起才有）
        "donor_whitelist": (
            # 版本确认：覆盖前必须能读到本机版本，用于校验快照来源
            "System/Library/CoreServices/SystemVersion.plist",
            # Wi-Fi（BCM4324，4324b5）与触摸（<机型>.mtprops）等固件，整目录
            "usr/share/firmware",
            # 蓝牙工具
            "usr/sbin/BlueTool",
            "usr/sbin/bluetoothd",
            # 机型文件
            f"System/Library/LaunchDaemons/com.apple.jetsamproperties.{files}.plist",
            f"System/Library/Frameworks/MediaToolbox.framework/{files}",
            f"System/Library/PrivateFrameworks/ACTFramework.framework/{files}",
            "System/Library/ProductDocuments/RegulatoryImages",
            f"System/Library/Watchdog/ThermalMonitor.bundle/{files}AP.bundle/Info.plist",
            f"Library/Audio/Tunings/{files}",
            # 基带固件与本机票据（bbticket.der、个性化的 sbl1.mbn），整目录约 50 MB
            *([f"usr/local/standalone/firmware/Baseband/{baseband}"] if baseband else []),
            # 本机个性化的 SEP 固件（ramdisk 加载 SEP，加密 Data 与 systembag 依赖）
            "usr/standalone/firmware/sep-firmware.img4",
        ),

        # 2026-12-27 J85 实机：设成默认进 DFU 后，原来能用的 ramdisk 启动链也起不来，没法再写回原版 LLB。原因未确认，A7 机型都禁用
        "llb_dfu_blocked": "改完后 iBEC 起不来，ramdisk 也进不去，无法写回原版 LLB",

        "ramdisk": {"version": "12.5.8", "password": "alpine", "port": 2223},
    }
