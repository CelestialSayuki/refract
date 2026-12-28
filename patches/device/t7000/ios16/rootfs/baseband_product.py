"""16：机型表里也没有 A8 iPhone 了（_TelephonyRadiosDetermineRadio 查不到就全清零，CommCenter 报 unrecognized machine/model）：
查表失败的分支改成直接给出 product 0x11、radio 1（16 的 Mav10）、vendor 1（高通），按 product 区分、0x11 落空的几项能力照 15 的值固定，
TelephonyUtil 和 libBasebandCapabilities 各有一份，两边都改。硬件配置取 0x3f（D21，本系统镜像的机型），设备类型因此是 iPhone。
DIAG 的 USB 位置（0x4100000，bus 4 port 1）按 N56 设备树的 usb-ehci2，只影响诊断口。
"""
from patches.device.t7000.rootfs import baseband_product


class BasebandProduct(baseband_product.BasebandProduct):
    id = "rootfs.baseband_product"
    edits = (
        (0x1937c7174, "3f310db9494027b03f350db9494027b03f390db91f810db9",
         "2a0280522a310db92a0080522a350db92a390db976000014"),         # _TelephonyRadiosDetermineRadio 查表失败：写 product / radio / vendor
        # TelephonyUtil 导出的能力函数
        (0x1937eb448, "08314db908850051", "2000805208000014"),       # MESASupported → 1
        (0x193800648, "1f390171", "15000014"),                       # TxPowerAntennaFreeSpaceConfigSupported → 1
        (0x1938006e0, "1f390171", "15000014"),                       # TxPowerMotionAlwaysSupported → 1
        (0x193800f4c, "883e2790", "1f000014"),                       # FusingDefaultCertID → 0xcc3153a8
        (0x1937ee07c, "1fe50071", "1f450071"),                       # DIAGGetUSBLocationID：cmp #0x39 → #0x11
        # libBasebandCapabilities 的同名能力（dispatch_once 的 block）
        (0x1ae1d7b34, "8caf669408840051", "2800805208000014"),       # radio::MESASupported → 1
        (0x1ae1da3b4, "6ca56694", "1e000014"),                       # fusing::defaultCertID → 0xcc3153a8
        (0x1ae1e26bc, "aa846694", "16000014"),                       # txpower::antennaFreeSpaceConfigSupported → 1
        (0x1ae1e277c, "7a846694", "16000014"),                       # txpower::motionAlwaysSupported → 1
        (0x1ae1dea0c, "1fe40071", "1f440071"),                       # diag::getUSBLocationID：cmp #0x39 → #0x11
        # GsmRadioPersonality::getHardwareConfiguration：取产品号的调用 → mov w0, #0x3f（D21）
        (0x1f0363e10, "a2cbad94", "e0078052"),
        # D21 的硬件配置 6 会置 Mav16 标志 +0x1fa，AttachApn 就用 Mav10 不认的 QMI 命令，软重启循环（BBError）。只清这一位
        (0x1f0364bb8, "69ea0739", "7fea0739"),
        # 构造函数给所有配置写 +0xb0 / +0xb1 = 1，Mav10 的配置 4 会清零，配置 6 不清：+0xb0 = 1 时激活走 QMIMav13ActivationCommandDriver，
        # Mav10 回 QMI_ERR_ENCODING。两个都取 0；+0x166（isAbleToMakeCalls）等 iPhone 能力字段仍是 D21 的
        (0x1f03645c4, "e9220079", "ff220079"),
    )
