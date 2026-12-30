"""iPad mini 4（A8/T7000）两个机型共用的部分；各机型只写自己的差别（devices/j96.py、j97.py）。

内核、iBSS/iBEC、系统镜像两个机型是同一份，只有设备树和 SEP 固件不同。iPhone 6 / 6 Plus 也是 T7000（CPID 都是 0x7000），
认设备要看型号（BDID：J96 0x08、J97 0x0a，iPhone 是 0x04、0x06）。
"""
from devices._ipad5 import ipad as _ipad


def ipad(board, **differences):
    return _ipad(
        board, name="iPad mini 4", soc="t7000", soc_name="Apple A8", cpu_cores=2,
        touch="multi-touch,j96",
        bluetooth_uart="uart1",
        # 每颗 MAX98721 功放的出厂配置（设备树 speaker-config，两颗相同）
        speaker_config="d116002900800092010078ffffffffff",
        # iPadOS 15.8.8 的扬声器保护参数：文件名、sha256（rootfs.speaker_dsp 用）
        speaker_params=("j96-aufx-spp3-appl.plist",
                        "d83d650645fd09ff739660d02955c69fef2e9d26c82e0e0748c081d07e755096"),
        # personality：内核 AGX 驱动的匹配项名；metal：Metal 驱动名；cores：PowerVR GX6450 是 4 核
        gpu={"personality": "AGXG4P_B0", "metal": "AGXMetalA8", "cores": 4},
        display="com.apple.driver.AppleH7ADBE0",       # 带 AppleMobileADBE0 的 kext
        **differences,
    )
