"""iPad Air 2 Wi-Fi 版（J81AP，iPad5,3）。

slices  Hardware 与 Update 在 s3、s5 的次序每次刷机不固定（用户多次刷机验证），这里的 3/5 只用来划保留分区；
        要用 Hardware 卷时按 role=0x140 找（Apfs.slice_by_role）。
"""
from devices._t7001 import ipad

DEVICE = ipad(
    "j81",
    product="iPad5,3",
    slices={"system": 1, "data": 2, "hardware": 3, "preboot": 4, "update": 5},
)
