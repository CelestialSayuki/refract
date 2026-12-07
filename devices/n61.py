"""iPhone 6（N61AP）：机型自身，与装哪个系统无关。"""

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
    "memory": {"base": 0x800000000, "size": 0x40000000},

    "native": {
        "version": "12",
        "profile": "n61",
        "build": "16H88",
        "ipsw": "iPhone_4.7_12.5.8_16H88_Restore.ipsw",
        "rootfs_entry": "038-87140-057.dmg",
        "logo": "Firmware/all_flash/applelogo@2x~iphone.im4p",
        # 相对 ipsw/cache/derived；首次需 DFU 解密
        "ibss": "extracted/n61ap_ios12/iBSS.n61.patched",
        "ibec": "extracted/n61ap_ios12/iBEC.n61.dec",
    },
    "slices": {"system": 1, "data": 2, "baseband": 3},
    "donor_whitelist": "patches.n61.donor_whitelist",

    "ramdisk": {"dir": "tools/SSHRD_Script/sshramdisk", "password": "alpine", "port": 2222},
}
