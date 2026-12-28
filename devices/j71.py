"""iPad Air Wi-Fi 版（J71AP，iPad4,1）。与蜂窝版（J72）同一份内核，只有设备树和 SEP 固件不同。

DeviceTree.j71ap 和 DeviceTree.j72ap 逐项比过：
  少了基带（baseband、usb-ehci1/hsic-baseband、uart3），Wi-Fi 模块是 syrah（J72 是 dureza），相机 sensor-type 是 0x20（J72 是 0x21），其余相同。
  触摸写的就是 multi-touch,j72，没有 multi-touch,j71。
"""
from devices._s5l8960x import ipad

DEVICE = ipad(
    "j71",
    name="iPad Air Wi-Fi",
    product="iPad4,1",
    product_id="ce08cc8e83885a02c3650de2a7796daeb1cb7c5f",
    cl_platform=0x25,               # 14.8 的 locationd 按 product-id 认成它
    touch="multi-touch,j72",
    amp="max98711",
)
