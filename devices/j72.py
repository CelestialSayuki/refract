"""iPad Air 蜂窝版（J72AP，iPad4,2）。

硬件标识取自 12.5.8（16H88）的 DeviceTree.j72ap：
  arm-io,s5l8960x / pmu,d2089 / multi-touch,j72 / audio-control,cs42l81 / charger,k48 / baseband,n41（HSIC，Mav7）
  蓝牙 bluetooth,n88、Wi-Fi 经 HSIC（BCM4324 一类）。同一份 IPSW 还含 J71、J73，机型差异只在 DT 与固件文件。
基带固件与 bbticket.der 在 System 的 /usr/local/standalone/firmware/Baseband/Mav7Mav8，Data 的 wireless/ 下只有日志和统计，没有 baseband_data。
"""
from devices._s5l8960x import ipad

DEVICE = ipad(
    "j72",
    name="iPad Air",
    product="iPad4,2",
    product_id="c2558dbe6773c46dc78f8f7e424baf1a6699b6cf",
    cl_platform=0x26,
    touch="multi-touch,j72",
    amp="max98711",
    baseband="Mav7Mav8",
)
