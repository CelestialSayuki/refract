"""iPhone 6s（N71mAP，S8003，A9）机型本身，与装哪个系统无关。

硬件标识取自 19H422 的 DeviceTree.n71map；原机系统为 iOS 15.8.8（19H422）。
slices 是原机 APFS 卷序，已按 2026-12-19 ramdisk 识别修正：1 System、2 Data、3 xART、4 Baseband Data、5 Hardware、6 Preboot、7 Update。
"""

DEVICE = {
    "id": "n71m",
    "name": "iPhone 6s",
    "product": "iPhone8,1",
    "model": "n71map",
    "soc": "s8003",
    "chip_id": 0x8003,
    "board_id": 0x04,
    "memory": {"base": 0x800000000, "size": 0x80000000},
    "cpu": {"compatible": "apple,twister", "arch": "ARM,v8", "cores": 2, "clang": "apple-a9"},
    "arm_io": {
        "": "arm-io,s8000", "aic": "aic,1", "pmgr": "pmgr1,s8000", "apcie": "apcie,s8003",
        "nvme-mmu0": "nvme-mmu,s8000", "dart-disp0": "dart,s8000", "mipi-dsim": "mipi-dsim-1,synopsys",
        "i2c0/display-pmu": "display-pmu,chestnut", "spi2/multi-touch": "multi-touch,n71,2",
    },
    "pmu": "d2255",
    "touch": "multi-touch,n71",  # 本机 iOS 实际匹配的 SPI 名称
    "touch_firmware": "C1F5B,1",
    "codec": "cs42l71",
    "charger": "sn2400",
    "gpu": "gpu,s8003",
    "display": {"controller": "adbe0,s8000", "lcd": "lcd,pinot", "width": 750, "height": 1334, "hz": 60, "stride": 3008, "alignment": 64},
    "native": {
        "version": "15",
        "os_version": "15.8.8",
        "profile": "n71m",
        "build": "19H422",
        "ipsw": "iPhone_4.7_15.8.8_19H422_Restore.ipsw",
        "rootfs_entry": "098-68805-067.dmg",
        "dt_entry": "Firmware/all_flash/DeviceTree.n71map.im4p",
        "kernel_entry": "kernelcache.release.n71",
        "xnu": "xnu-8020.241.44~1",
        "target": "RELEASE_ARM64_S8000",
        # 相对 ipsw/cache/derived；首次需 DFU 解密
        "ibss": "extracted/n71map_ios15/iBSS.n71m.patched",
        "ibec": "extracted/n71map_ios15/iBEC.n71m.dec",
    },
    "slices": {"system": 1, "data": 2, "xart": 3, "baseband": 4, "hardware": 5, "preboot": 6, "update": 7},
    # 19H384 正常 iOS 的 IORegistry 与原始卷清单分别核验过的角色。
    "native_volume_roles": {"system": 1, "data": 64, "xart": 256, "baseband": 128,
                            "hardware": 320, "preboot": 16, "update": 192},
    # 6s 仅允许独立卷实验。默认分配到空卷还不足以防止手选或旧记录覆盖原机。
    "preserve_native_volumes": True,
    "donor_whitelist": "patches.device.n71m.donor_whitelist",
    # A9/iOS 15 没有 N56/J81 的 IOLLBFirmwareDevice；ticket 从 System/Preboot 的 apticket.der 取
    "supports_llb": False,
    "im4m_source": "apticket",
    "ramdisk": {"version": "15.8.8", "password": "alpine", "port": 2225},
}
