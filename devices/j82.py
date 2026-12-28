"""iPad Air 2 蜂窝版（J82AP，iPad5,4）。

slices  取自一台实机，比 J81 多一个基带数据卷（s3）：永不分配、不格式化，slots identify 按 role 0x80 核对。
"""
from devices._t7001 import ipad

DEVICE = ipad(
    "j82",
    product="iPad5,4",
    slices={"system": 1, "data": 2, "baseband": 3, "hardware": 4, "preboot": 5, "update": 6},
    baseband="Mav10",
)
