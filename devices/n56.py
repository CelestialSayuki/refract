"""iPhone 6 Plus（N56AP）：机型自身，与装哪个系统无关。

native  原机最后一个官方系统。s1/s2 上的就是它；iBSS/iBEC、SEP 固件、开机 logo 与 donor 快照都从这里取。
slices  原机分区：系统、数据、基带。新系统不能用 data 与 baseband。
"""

DEVICE = {
    "id": "n56",
    "name": "iPhone 6 Plus",
    "soc": "t7000",
    "model": "n56ap",
    "product": "iPhone7,1",
    "pmu": "d2186",
    "touch": "multi-touch,n56",
    "codec": "CS42L67",
    "charger": "SN2400",
    "memory": {"base": 0x800000000, "size": 0x40000000},

    "native": {
        "version": "12",
        "profile": "n56",
        "build": "16H88",
        "ipsw": "iPhone_5.5_12.5.8_16H88_Restore.ipsw",
        "rootfs_entry": "038-87140-057.dmg",
        # 相对 ipsw/cache/derived；首次需 DFU 解密
        "ibss": "extracted/n56ap_ios12/iBSS.n56.patched",
        "ibec": "extracted/n56ap_ios12/iBEC.n56.dec",
    },
    "slices": {"system": 1, "data": 2, "baseband": 3},
    # 覆盖 s1 前要快照下来的原机文件
    "donor_whitelist": "patches.n56.shared.donor_whitelist",

    "ramdisk": {"dir": "tools/SSHRD_Script/sshramdisk", "password": "alpine", "port": 2223},
}
