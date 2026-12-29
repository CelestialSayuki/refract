"""版本差异的推导配置：构建时现扫原机 12.5.8 和目标两份内核，扫不准的按这里的规则来。J72、N56、N61 共用，由 Epitaxy 的 steps 调用。

环境变量由 steps 设：REFRACT_STEP 是 <型号>-<版本>，REFRACT_KERNEL12 是原机内核，REFRACT_SIBLINGS 是第一遍（siblings.py）推出来的共有基类。
kernels.py 和各机型的登记按 13 的槽号、偏移写；12→13 只有 SLOTS13、FIELDS13 这点固定的变化，用 slot、field 换回 12 的。
"""
import os
from pathlib import Path

from core import firmware
from patches.shared.kc.carry import kernels as C
from patches.lib.epitaxy.classes import pool, siblings, steps

FB, DP = C.FB, C.DP
SOURCES12 = {"ipad4": (0xfffffff007bdcaac, 0xfffffff007c0740c), "iphone7": (0xfffffff007cb0d60, 0xfffffff007cdb6c0)}     # 12.5.8：J72；N56、N61 是同一份

# 12 → 13：OSMetaClassBase 在槽 12 插了一个虚函数，之后的都 +1；再有增减的列在这里 {类: ((12 的槽, 位移), …)}，从那一槽起；None 是 13 删掉的一段
SLOTS13 = {
    FB: ((212, 2), (213, 3), (226, None), (270, -41), (286, -40), (330, -39), (336, -37), (338, -36)),
    DP: ((213, 2), (274, 3), (288, None), (290, 1)),
    "IOAVController": ((213, 2),),
    "IODPDevice": ((190, None), (191, 2), (280, 3), (305, 4), (309, None), (322, 5), (328, 6)),
    "IOAVDevice": ((190, 2),),
    "IOSurface": ((71, 2),),
    "IO80211P2PInterface": ((181, 2),),
    "IO80211VirtualInterface": ((181, 2),),
}
# 字段同样：{类: ((12 的偏移, 位移), …)}
FIELDS13 = {FB: ((0xcd0, -8),), "IOSurface": ((0x3c8, 16),), "IOSurfaceRoot": ((0xa0, -16),), "CCLogStream": ((0xb80, 128),),
            "IO80211P2PInterface": ((0xa8, 8),), "IO80211VirtualInterface": ((0xa8, 8),)}

# 扫不准的虚函数：{类: ((12 的槽, 新槽[, 连着几个]), …)}。这些要么两边隔得远、函数改得认不出来，要么是驱动自己重写的，逐个核对过
SLOTS = {
    "AppleA7IOP": ((168, 170),),
    "AppleARMMIPIDSIController": ((168, 169), (170, 171, 4)),
    "AppleD2207PMU": ((178, 179, 2), (181, 185, 2)),
    "AppleDialogPMU": ((178, 179, 2), (181, 185, 2)),
    "IOAVController": ((216, 194), (218, 218)),
    "IOAVVideoInterface": ((171, 177),),
    "IOAccelEventMachineFast2": ((55, 58, 4),),
    "IOAccelFIFOChannel2": ((25, 26),),
    "IOAccelMemoryMap": ((24, 26, 3),),
    "IOAccelStatistics2": ((13, 14),),
    "IOSlaveCPU": ((167, 168), (168, 170)),
    "IOUSBHostPipe": ((30, 32, 2),),
    "OSMetaClass": ((12, 13),),
    **dict.fromkeys(("IO80211PeerMonitor", "IO80211ControllerMonitor"), ((13, 14, 2),)),
    **dict.fromkeys(("CCDataPipeBlobOS", "CCDataPipeBlobOD"), ((12, 13, 5),)),
    "IO80211QueueCall": ((12, 13, 2),),
}
# 12 → 13 两版相近，直接扫就准，只有这几个例外
KEPT_13 = {FB: {270: 229, 335: 296, 336: 299}, "IO80211Controller": {254: 255, 258: 261, 280: 284, 286: 294}, "IOGraphicsAccelerator2": {191: 192},
           "IOAccelFIFOChannel2": {25: 26}, "IOUSBHostIOSource": {31: 32}, "IOUSBHostPipe": {30: 31, 31: 32}, "IODPDevice": {280: 283}}
FACTS_13 = {"IOGraphicsAccelerator2": [(0x1dc, 0x1f0, 4), (0x1e0, 0x1f4, 4), (0xbb4, 0xc2c, 4)], "AppleARMRTC": [(0xdc, 0xe4, 4)], "IOAccelCommandQueue2": [(0x560, 0x5a0, 8)]}
# 只有某几版是这样的
SLOTS_IN = {
    (14,): {
        "AppleCSSPIAudio": ((278, 284), (279, 286, 3)),
        "AppleEmbeddedAudio": ((178, 183, 2), (278, 284), (279, 286, 3)),
        "AppleUSBEHCIPort": ((188, 191), (190, 193, 3)),
        "AppleUSBHSICPort": ((190, 193, 3), (213, 215)),
        "AppleUSBOHCIPort": ((188, 191), (203, 205)),
        "CCLogStream": ((167, 168, 10), (178, 179, 4)),
        "IO80211Controller": ((254, 255), (255, 257), (257, 260, 2), (287, 299)),
        "IO80211P2PInterface": ((170, 171), (178, 179, 3), (189, 191)),
        "IO80211VirtualInterface": ((170, 171), (178, 179, 3)),
        DP: ((194, 195), (196, 197), (216, 194), (218, 218), (246, 244, 2), (276, 273, 4), (281, 277), (283, 278, 5), (292, 286, 4)),
        "IODPDevice": ((280, 288, 2),),
    },
    (14, 15): {
        "AppleARMIISAudioDevice": ((226, 229, 3),),
    },
    (14, 15, 16): {
        "AppleTriStarDock": ((167, 180), (214, 231)),
        "IOAccessoryDock30Pin": ((167, 180),),
    },
    (15,): {
        "AppleCSSPIAudio": ((278, 286), (279, 288, 3)),
        "AppleEmbeddedAudio": ((178, 184, 2), (278, 286), (279, 288, 3)),
        "AppleUSBEHCIPort": ((188, 189), (190, 191, 3), (208, 209), (210, 211), (213, 214)),
        "AppleUSBHSICPort": ((190, 191, 3), (213, 214)),
        "AppleUSBOHCIPort": ((188, 189), (203, 204), (208, 209), (210, 211), (213, 214)),
        "CCIOReporterLogStream": ((169, 170, 5),),
        "CCLogStream": ((167, 168, 10), (178, 178, 4)),
        "IO80211Controller": ((254, 257), (255, 259), (257, 262, 2), (287, 302)),
        "IO80211P2PInterface": ((170, 172), (178, 180, 3), (189, 192)),
        "IO80211VirtualInterface": ((170, 172), (178, 180, 3)),
        "IODPDevice": ((280, 289, 2),),
    },
    (15, 16, 17): {
        DP: ((194, 195), (196, 197), (216, 194), (218, 218), (246, 245, 2), (276, 274, 4), (281, 278), (283, 279, 5), (292, 287, 4)),
    },
    (16,): {
        "AppleUSBHSICPort": ((192, 194), (213, 213)),
        "IOSkywalkEthernetInterface": ((171, 173, 3), (186, 191), (187, 193), (191, 199), (192, 201, 2)),
        "IOSkywalkNetworkInterface": ((171, 173, 3), (190, 199, 5)),
    },
    (16, 17): {
        "AppleCSSPIAudio": ((278, 282, 4),),
        "AppleEmbeddedAudio": ((178, 182, 2), (278, 282, 4)),
        "IODPDevice": ((280, 290, 2),),
    },
    (17,): {
        "AppleTriStarDock": ((167, 196), (214, 250)),
        "AppleUSBHSICPort": ((192, 193), (213, 212)),
        "IOAccessoryDock30Pin": ((167, 196),),
        "IOSkywalkEthernetInterface": ((171, 173, 3), (186, 191), (187, 193)),
        "IOSkywalkNetworkInterface": ((171, 173, 3),),
    },
}
# 显示基类整个重排过，写全；没提到的 226～269 是删了的
DISPLAY = {
    14: ((0, 0, 12), (12, 13, 155), (167, 257), (168, 169, 6), (181, 183, 3), (195, 198, 5), (201, 205, 3), (206, 211, 2), (209, 213, 2), (214, 219, 12), (270, 232), (272, 248, 2), (274, 263, 6), (280, 271, 2), (282, 245), (283, 273, 3), (286, 277, 3), (289, 285, 13), (302, 240, 4), (306, 236, 2), (310, 299), (311, 301, 9), (321, 310, 9), (330, 320, 6), (336, 327, 2), (339, 332)),
    15: ((0, 0, 12), (12, 13, 155), (167, 250), (168, 169, 6), (181, 183, 3), (195, 198, 5), (201, 205, 3), (206, 211, 2), (209, 213, 2), (214, 219), (223, 221, 3), (270, 225), (272, 241, 2), (274, 256, 6), (280, 264, 2), (282, 238), (283, 266, 3), (286, 270, 3), (289, 279, 13), (302, 233, 4), (306, 229, 2), (310, 293), (311, 295, 9), (321, 304, 8), (329, 314), (330, 317, 6), (336, 324, 2), (339, 333)),
    16: ((0, 0, 12), (12, 13, 155), (167, 252), (168, 169, 6), (181, 183, 3), (195, 198, 5), (201, 205, 3), (206, 211, 2), (209, 213, 2), (214, 219), (223, 221, 3), (270, 226), (272, 242, 2), (274, 260, 6), (280, 268, 2), (282, 239), (283, 270, 3), (286, 274, 3), (289, 281, 13), (302, 234, 4), (306, 230, 2), (310, 295, 10), (321, 305, 8), (329, 315), (330, 318, 6), (336, 326, 2), (339, 335)),
    17: ((0, 0, 12), (12, 13, 155), (167, 262), (168, 169, 6), (181, 183, 3), (195, 198, 5), (201, 205, 3), (206, 211), (207, 213), (209, 214, 2), (214, 220), (223, 222, 3), (270, 227), (272, 245, 2), (274, 274, 6), (280, 282, 2), (282, 241), (283, 284, 3), (286, 288, 3), (289, 295, 13), (302, 235, 4), (306, 231, 2), (310, 309, 10), (321, 319, 8), (329, 330), (330, 333, 3), (333, 337, 3), (336, 342, 2), (339, 352)),
}
# 扫不准的字段：(12 偏移, 新偏移, 宽度)。0x1dc 起是写性能统计、按字符串键对出来的
SAME_FIELDS = {"IOGraphicsAccelerator2": [(0x1dc, 0x1f0, 4), (0x1e0, 0x1f4, 4), (0xbb4, 0xc24, 4)], "AppleARMRTC": [(0xdc, 0xec, 4)]}
# 同上，只有某一版的。IOSurface：字节数、“要不要先占好页”的标志（17 收进了位域）；USB 设备端：DMA 命令的选项字节
FIELDS_IN = {16: {"IOSurface": [(0xac, 0xac, 4), (0x201, 0x209, 1)]}, 17: {"IOSurface": [(0xac, 0x90, 4)], "IOUSBDeviceController": [(0x1e0, 0x1e0, 1)]}}
# 基类大小变了，搬过来的子类自己的字段挪多少（没列的：基类变小就留在原位）
OWN_SHIFT = {"IOAccelResource2": -24, "IOGraphicsAccelerator2": 152, DP: 0, "IOAVController": 0}
# 显示接口服务：最后一段并进了基类，和 kernels.DP_FIELDS 是同一块
AV_SERVICE = [(0x108, 0x148, 4), (0x110, 0x140, 8), (0x358, 0x98, 0x24)]
# 显示基类的字段，同上
FIELDS = {
    14: [(0xbc8, 0xc08, 0x60)],
    15: [(0xc6c, 0x1088, 1), (0xc24, 0xffc, 4), (0xbd0, 0xf80, 4), (0xbd4, 0xf88, 4), (0xbd8, 0xf8c, 4), (0xbe1, 0xfb9, 1), (0xbe2, 0xfba, 1)],
    16: [(0xc6c, 0x1520, 1), (0xc24, 0x1494, 4), (0xbd0, 0x1418, 4), (0xbd4, 0x1420, 4), (0xbd8, 0x1424, 4), (0xbe1, 0x1451, 1), (0xbe2, 0x1452, 1)],
    17: [(0xc6c, 0x1780, 1), (0xc24, 0x16ec, 4), (0xbd0, 0x1670, 4), (0xbd4, 0x1678, 4), (0xbd8, 0x167c, 4), (0xbe1, 0x16a9, 1), (0xbe2, 0x16aa, 1), (0xc79, 0x178f, 1)],
}


def _back(steps13, new):
    """13 的编号 → 12 的。"""
    at = [(a, d, end) for (a, d), (end, _) in zip(steps13, (*steps13[1:], (1 << 40, 0)))]
    return next((new - d for a, d, end in at if d is not None and a <= new - d < end), None)


def slot(cls, new):
    """13 的槽号 → 12 的；13 新增的返回 None。"""
    return _back(((0, 0), (12, 1), *SLOTS13.get(cls, ())), new)


def field(cls, new):
    """13 的字段偏移 → 12 的。"""
    return _back(((0, 0), *FIELDS13.get(cls, ())), new)


def table(name, kernel, version):
    """12 → version 的差异，后台现算；返回取它的函数（见 steps.begin）。kernel：原机 12.5.8 内核，name 是它的型号（SOURCES12）。"""
    return steps.begin(__name__, f"{name}-{version}", [Path(__file__), Path(C.__file__), kernel, C.new(version)], {"REFRACT_KERNEL12": str(kernel)}, version > 13)


def facts(name, version, found):
    """found：siblings.py 推出来的共有基类，还没跑时没有。"""
    ctor, pure = SOURCES12[name]
    if version == 13:
        return dict(K12_PATH=Path(os.environ["REFRACT_KERNEL12"]), K13_PATH=C.new(13), CTOR12=ctor, CTOR13=C.CTOR13[13], PURE12=pure,
                    IOSERVICE_N12=167, SLOT_SHIFT=1, KEPT_VSLOTS=KEPT_13, FACTS=FACTS_13)
    out = dict(K12_PATH=Path(os.environ["REFRACT_KERNEL12"]), K13_PATH=C.new(version), CTOR12=ctor, CTOR13=C.CTOR13[version], PURE12=pure,
               IOSERVICE_N12=167, SLOT_SHIFT=1, OWN_SHIFT=OWN_SHIFT | dict.fromkeys(("IO80211VirtualInterface", "IO80211P2PInterface"), 24 if version == 14 else 8), DEEP_NEW=True, RENAMED={FB: C.LEGACY},
               REPLACED=frozenset(C.OLD_WIFI if version > 15 else ()))                 # 16、17 的无线框架整个换成旧的，没有对应
    if not found:
        return out
    kept = siblings.load(found, FB, DP, "IODPDevice", "IOAVController", "IOAVDevice")
    gone = {FB: {*range(226, 270), *(slot(FB, i) for i in C.FB_GONE[version])}, DP: {slot(DP, i) for i in C.DP_GONE}}
    for cls, rows in {**gone, "IOAVController": gone[DP]}.items():
        for i in rows:
            kept.get(cls, {}).pop(i, None)
    for rules in (SLOTS, *(rows for only, rows in SLOTS_IN.items() if version in only), {FB: DISPLAY[version]}):
        for cls, rows in rules.items():
            kept.setdefault(cls, {}).update({i + k: j + k for i, j, *n in rows for k in range(*n or (1,))})
    fields, known = siblings.load_fields(found) | SAME_FIELDS, {a for a, *_ in FIELDS[version]}
    fields[FB] = sorted([row for row in fields.get(FB, []) if row[0] not in known] + FIELDS[version])
    for cls, rows in FIELDS_IN.get(version, {}).items():
        fields[cls] = [*fields.get(cls, ()), *rows]
    if version == 17:
        fields["IOSlaveProcessor"] = [(0x98, 0x90, 0x18)]
    return {**out, "KEPT_VSLOTS": kept, "GONE_SLOTS": gone, "FACTS": fields,
            "MOVED_FIELDS": C.MOVED_FIELDS[version] | {"IOGraphicsAccelerator2": [(0, 0, 0x1a1)], "IOAVController": C.DP_FIELDS, DP: C.DP_FIELDS,
                                                         **dict.fromkeys(("IOAVService", "IODPService"), AV_SERVICE)}}


STEP = os.environ.get("REFRACT_STEP")
if STEP:                                                                               # 当配置用（steps 开的子进程）；平时只取 table、slot、field
    NAME, A_FAMILIES = pool.name(), ("com.apple.driver.ApplePMGR",)
    globals().update(facts(*STEP.split("-")[:1], int(STEP.split("-")[1]), os.environ.get("REFRACT_SIBLINGS")))
