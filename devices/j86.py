"""iPad mini 2 蜂窝版（J86AP，iPad4,5）。

硬件标识取自 12.5.8（16H88）的 DeviceTree.j86ap：和 J85 相同，多一个基带（Mav7，和 J72 同一份固件）。
"""
from devices._s5l8960x import ipad

DEVICE = ipad(
    "j86",
    name="iPad mini 2",
    product="iPad4,5",
    product_id="30717ddfd76a17fee4e40221052cda86425f1cb6",
    cl_platform=0x2d,               # 12.5.8、14.8、15.8.8 的 locationd 按 product-id 都认成它
    touch="multi-touch,j85",
    amp="cs35l19",
    baseband="Mav7Mav8",
)
