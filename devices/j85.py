"""iPad mini 2 Wi-Fi 版（J85AP，iPad4,4）。

硬件标识取自 12.5.8（16H88）的 DeviceTree.j85ap：
  arm-io,s5l8960x / pmu,d2089 / multi-touch,j85 / audio-control,cs42l81 + 功放 cs35l19 / charger,k48，没有基带
  蓝牙 bluetooth,n88、Wi-Fi 经 HSIC（BCM4324，固件 vidal）。
"""
from devices._s5l8960x import ipad

DEVICE = ipad(
    "j85",
    name="iPad mini 2",
    product="iPad4,4",
    product_id="62a30f71d86d4474e411e47a955c17527cc1ae6a",
    cl_platform=0x2b,               # 12.5.8 和 15.8.8 的 locationd 按 product-id 都认成它
    touch="multi-touch,j85",
    amp="cs35l19",
    audio_product={"ios15": 42, "ios16": 50},     # 15.8.8 实机日志：Unknown product ID (42)；16.7.16 按同一个机型名函数查出
    accept_builds=("16H62",),       # 12.5.5：macOS 12 是在停在这一版的机器上装的，驱动仍从 12.5.8 的 IPSW 取
)
