"""iPhone 6（N61AP）：机型自身，与装哪个系统无关。

native  原机最后一个官方系统。s1/s2 上的就是它；iBSS/iBEC、SEP 固件、开机 logo 与 donor 快照都从这里取。
slices  原机分区：系统、数据、基带。新系统不能用 data 与 baseband。

硬件标识全部取自本机 12.5.8（16H88）IPSW 里的 DeviceTree.n61ap：
  arm-io,t7000 / pmu,d2186 / multi-touch,n61 / audio-control,cs42l67 / charger,sn2400
"""

DEVICE = {
    "id": "n61",
    "name": "iPhone 6",
    "soc": "t7000",
    "model": "n61ap",
    "product": "iPhone7,2",
    "pmu": "d2186",
    "touch": "multi-touch,n61",
    "codec": "CS42L67",
    "charger": "SN2400",
    # 蓝牙产品类型（BCM_4350C2 组，身份字节取自本机 12.5.8 bcm4350 配置表）
    "bluetooth_product_type": "172a43569a472d69a2e455635e5592b4c42ab4d1",
    "wifi_firmware": "tempranillo",
    "memory": {"base": 0x800000000, "size": 0x40000000},
    # 开机 logo：4.7 寸 750×1334 用 @2x（6 Plus 是 @3x）
    "logo": "Firmware/all_flash/applelogo@2x~iphone.im4p",

    "native": {
        "version": "12",
        "profile": "n61",
        "build": "16H88",
        "ipsw": "iPhone_4.7_12.5.8_16H88_Restore.ipsw",
        "rootfs_entry": "038-87263-058.dmg",
        # 相对 ipsw/cache/derived；首次需 DFU 解密
        "ibss": "extracted/n61ap_ios12/iBSS.n61.patched",
        "ibec": "extracted/n61ap_ios12/iBEC.n61.dec",
    },
    "slices": {"system": 1, "data": 2, "baseband": 3},
    # 覆盖 s1 前要快照下来的原机文件
    "donor_whitelist": "patches.n61.shared.donor_whitelist",

    "ramdisk": {"dir": "tools/SSHRD_Script/sshramdisk", "password": "alpine", "port": 2224},
}
