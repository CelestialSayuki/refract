"""iPad5,x 四个机型（iPad Air 2：J81、J82，iPad mini 4：J96、J97）共用的部分。

native  原机最后一个官方系统 iPadOS 15.8.8（19H422）。s1/s2 上的就是它；iBSS/iBEC、SEP 固件与 donor 快照都从这里取。
        四个机型在同一份 IPSW 里，系统镜像、恢复 ramdisk、开机 logo 是同一份；内核、iBSS/iBEC 按芯片分两份
        （A8X：ipad5b，A8：ipad5），设备树和 SEP 固件每个机型一份。
硬件标识取自 15.8.8 的设备树，四个机型相同的写在这里，按芯片不同的写在 _t7001.py、_t7000.py。
"""


def ipad(board, *, name, soc, product, slices, baseband=None, **chip):
    """board：机型代号（j81）；slices：原机分区；baseband：基带型号，没有基带不写；chip：按芯片不同的硬件值。"""
    return {
        "id": board,
        "name": name,
        "soc": soc,
        "model": f"{board}ap",
        "product": product,
        "pmu": "d2207",
        "codec": "cs42l81",
        "charger": "k48",
        **chip,
        **({"baseband": baseband} if baseband else {}),
        "memory": {"base": 0x800000000, "size": 0x80000000},

        "native": {
            "version": "15",
            "profile": board,
            "build": "19H422",
            "ipsw": "iPad_64bit_TouchID_15.8.8_19H422_Restore.ipsw",
            "rootfs_entry": "098-68727-067.dmg",
        },
        "slices": slices,
        # 覆盖 s1 前要快照下来的原机文件
        "donor_whitelist": (
            "System/Library/CoreServices/SystemVersion.plist",
            # 本机个性化的 SEP 固件：覆盖 s1 后 ramdisk 加载 SEP（加密 Data、systembag）只能从快照取
            "usr/standalone/firmware/sep-firmware.img4",
            # Wi-Fi（BCM4350）、蓝牙、触控等用户态加载的固件（rootfs/finish.py 整目录拷）
            "usr/share/firmware",
            # 出厂数据：15 实际在 Hardware 卷，这里只是指过去的路径（快照为空）；收尾直接从 Hardware 卷拷
            "System/Library/Caches/com.apple.factorydata",
        ),

        # 这几台没有 12.5.x，ramdisk 用原机版本
        "ramdisk": {"version": "15.8.8", "password": "alpine", "port": 2223,
                    "kernel_patch": "patches.system.macos12.kc.ramdisk_kernel"},
    }
