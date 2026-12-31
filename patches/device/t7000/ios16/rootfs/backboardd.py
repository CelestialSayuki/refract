"""A8 iPhone 的 backboardd：忽略集成的接近传感器服务（system/ios16/rootfs/backboardd.py），接近检测照 12。

接近检测照 12：N56 12 的 backboardd 用 BKGrapeIntegratedProximitySensorHardware 给触摸服务设 InputDetectionMode
（-[... _HIDDetectionModeForDetectionMode:pocketTouchesExpected:]：面部 1、口袋 5、正常 0、锁定的 0xfe/0xff 原样），
从不发 TouchDetectionMode。16 只剩 -[BKHIDUITouchDetectionModeDigitizerServiceWrapper applyUIMode:]
（0x100080da8），发 TouchDetectionMode（面部 2、口袋 1、正常 0、唤醒 0xfe、关 0xff，外加 0x100 按钮标记），
芯片的接近检测从不打开（实测盖住听筒没有任何接近事件）。MultitouchHID 16 对 InputDetectionMode 的处理与 12 同
（集成接近时下发给固件，没有接近才换算成触摸模式），所以把这个函数改成 12 的键和值：
  0x100080e10 mov w21,#2 → #1（面部）；0x100080e88 mov x21,x0（pocketTouchesExpected 0/1）→ add w21,w0,w0,lsl#2（0/5）；
  0x100080e24 orr w9,w21,#0x100 → mov w9,w21（12 没有按钮标记）；0x100080f44 键 CFString TouchDetectionMode → InputDetectionMode。
日志里的模式名按旧表查，面部会显示成 pocketTouchesExpected/0x1，只是显示。
"""
from patches.system.ios16.rootfs import backboardd

# (文件偏移, 原指令, 新指令)：applyUIMode: 改发 12 的 InputDetectionMode
INPUT_DETECTION = (
    (0x80E10, 0x52800055, 0x52800035),   # mov w21,#2 → mov w21,#1
    (0x80E24, 0x321802A9, 0x2A1503E9),   # orr w9,w21,#0x100 → mov w9,w21
    (0x80E88, 0xAA0003F5, 0x0B000815),   # mov x21,x0 → add w21,w0,w0,lsl #2
    (0x80F44, 0x10303EA3, 0x10303DA3),   # adr x3,@"TouchDetectionMode" → @"InputDetectionMode"（0x1000e16f8）
)


class Backboardd(backboardd.Backboardd):
    id = "rootfs.backboardd"
    note = "backboardd 忽略集成接近传感器服务；接近检测照 12 发 InputDetectionMode"
    edits = INPUT_DETECTION
