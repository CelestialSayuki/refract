"""iPad Air 2（A8X/T7001）两个机型共用的部分；各机型只写自己的差别（devices/j81.py、j82.py）。

内核、iBSS/iBEC、系统镜像两个机型是同一份，只有设备树和 SEP 固件不同。
"""
from devices._ipad5 import ipad as _ipad


def ipad(board, **differences):
    return _ipad(
        board, name="iPad Air 2", soc="t7001", soc_name="Apple A8X", cpu_cores=3,
        touch="multi-touch,j82",
        bluetooth_uart="uart3",
        # 每颗 MAX98721 功放的出厂配置（设备树 speaker-config，两颗相同）
        speaker_config="d116002a00840003010050ffffffffff",
        # iPadOS 15.8.8 的扬声器保护参数：文件名、sha256（rootfs.speaker_dsp 用）
        speaker_params=("j81-aufx-spp3-appl.plist",
                        "8660eea8393268b1b95e873d9c923f0e418c4ef1e573f432e17ea7912126821b"),
        # personality：内核 AGX 驱动的匹配项名；metal：Metal 驱动名；cores：PowerVR GXA6850 是 8 核
        gpu={"personality": "AGXG4G_A0", "metal": "AGXMetalA8X", "cores": 8},
        display="com.apple.driver.AppleH7GADBE0",      # 带 AppleMobileADBE0 的 kext
        **differences,
    )
