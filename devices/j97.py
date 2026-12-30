"""iPad mini 4 蜂窝版（J97AP，iPad5,2）。

slices  没有实机核对过，照同一份 IPSW 的 J82 写：比 J96 多一个基带数据卷（s3），永不分配、不格式化，
        slots identify 按 role 0x80 核对。
"""
from devices._t7000 import ipad

DEVICE = ipad(
    "j97",
    product="iPad5,2",
    slices={"system": 1, "data": 2, "baseband": 3, "hardware": 4, "preboot": 5, "update": 6},
    baseband="Mav10",
)
