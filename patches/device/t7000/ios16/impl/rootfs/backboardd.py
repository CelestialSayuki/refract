"""16.7.16 backboardd 忽略没有 Placement 的接近传感器服务，不再把 NSNull 当包装器用。

N56 的接近传感器集成在触摸控制器里：mtmergeprops 加载 N56.mtprops 固件后，MultitouchHID 给
AppleMultitouchN1SPI 服务加上 (0xff00, 8) 的 usage pair。16 的 backboardd 只认独立接近传感器：
-[BKHIDUISensorServiceMatchingWrapper matcher:servicesDidMatch:] 用 bs_map: 把服务映射成包装器，
接近传感器的工厂块在 Placement != 1 时记 "ignoring discrete prox service ... not top placement" 并返回 nil，
bs_map: 把 nil 存成 NSNull，随后 _applyUIMode:toWrappers: 发 applyUIMode: 给 NSNull，backboardd abort，
SpringBoard 跟着反复重启（第 28 轮，-[NSNull applyUIMode:]）。

改法：0x1000607ec 的 bl bs_map: 换成同签名的 bl bs_compactMap:（backboardd 自带 stub），nil 直接丢弃。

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
import struct

from patches.device.t7000.ios16.impl.rootfs.common import OUT, os_root, put, sign

SITE = 0x607EC                 # 0x1000607ec，文件偏移 = 虚拟地址 - 0x100000000
BS_MAP = 0x96120               # stub: bs_map:
BS_COMPACT_MAP = 0x96080       # stub: bs_compactMap:


def _bl(pc, target):
    return 0x94000000 | (((target - pc) >> 2) & 0x3ffffff)


# (文件偏移, 原指令, 新指令)：applyUIMode: 改发 12 的 InputDetectionMode
INPUT_DETECTION = (
    (0x80E10, 0x52800055, 0x52800035),   # mov w21,#2 → mov w21,#1
    (0x80E24, 0x321802A9, 0x2A1503E9),   # orr w9,w21,#0x100 → mov w9,w21
    (0x80E88, 0xAA0003F5, 0x0B000815),   # mov x21,x0 → add w21,w0,w0,lsl #2
    (0x80F44, 0x10303EA3, 0x10303DA3),   # adr x3,@"TouchDetectionMode" → @"InputDetectionMode"（0x1000e16f8）
)


def compact_services(source):
    """跳过没有包装器的 HID 服务，保持触控硬件的检测模式不变。"""
    data = bytearray(source)
    if struct.unpack_from("<I", data, SITE)[0] != _bl(SITE, BS_MAP):
        raise ValueError("backboardd bs_map: 调用点变化")
    struct.pack_into("<I", data, SITE, _bl(SITE, BS_COMPACT_MAP))
    return data


def patch_data(source):
    data = compact_services(source)
    for offset, old, new in INPUT_DETECTION:
        if struct.unpack_from("<I", data, offset)[0] != old:
            raise ValueError(f"backboardd applyUIMode: {offset:#x} 不是 {old:#x}")
        struct.pack_into("<I", data, offset, new)
    return data


def build():
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / "backboardd"
    path.write_bytes(patch_data((os_root() / "usr/libexec/backboardd").read_bytes()))
    cdhash = sign(path)
    (OUT / "backboardd.cdhashes").write_text(cdhash + "\n")
    return cdhash


def deploy(rd, mnt):
    put(rd, OUT / "backboardd", f"{mnt}/usr/libexec/backboardd")
