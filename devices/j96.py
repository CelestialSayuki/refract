"""iPad mini 4 Wi-Fi 版（J96AP，iPad5,1）。

slices  只用来划保留分区。Hardware 与 Update 的次序每次刷机不固定：上机的那台 s3 是 Update、s5 是 Hardware，和这里写的相反；
        要用 Hardware 卷时按 role=0x140 找（Apfs.slice_by_role）。
"""
from devices._t7000 import ipad

DEVICE = ipad(
    "j96",
    product="iPad5,1",
    slices={"system": 1, "data": 2, "hardware": 3, "preboot": 4, "update": 5},
)
