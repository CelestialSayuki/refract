"""iPad mini 2 蜂窝版（J86AP，iPad4,5）。

16H88 的 J86 和 J85 共用 ipad4b 内核。J86 的触摸匹配名仍是 multi-touch,j85，
机型文件则用 J86。基带和 J72 一样为 baseband,n41，固件为 Mav7Mav8。
"""
from devices._s5l8960x import ipad

DEVICE = ipad(
    "j86",
    name="iPad mini 2 (Cellular)",
    product="iPad4,5",
    product_id="30717ddfd76a17fee4e40221052cda86425f1cb6",
    cl_platform=None,  # 仅 iPadOS 的运动传感器补丁用，未核对
    touch="multi-touch,j85",
    amp="cs35l19",
    baseband="Mav7Mav8",
)
