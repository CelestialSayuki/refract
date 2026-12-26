"""版本差异表的生成配置：相邻两版的原版内核对照，只写按类名认的事实。J72、N56、N61 共用，由 Epitaxy 的 steps.made 调用。

环境变量由 steps.made 设：REFRACT_STEP 是哪一段（ipad4-12-13、iphone7-12-13：原机 12.5.8 → J96 13.7；13-<版本>：J96 13.7 → 目标内核），
REFRACT_KERNEL12 是原机内核，REFRACT_SIBLINGS 是第一遍（siblings.py）推出来的共有基类。
"""
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from core import firmware
from patches.shared.impl.carry import common as C
from patches.lib.epitaxy.classes import siblings, steps

FB, DP = C.FB, C.DP
KERNEL13 = "j96-17H35/kernel.raw"
SOURCES12 = {"ipad4": (0xfffffff007bdcaac, 0xfffffff007c0740c), "iphone7": (0xfffffff007cb0d60, 0xfffffff007cdb6c0)}     # 12.5.8：J72；N56、N61 是同一份
_CTOR = 0xfffffff0075b846c

# 近亲作证也推不出来、逐个核对过的显示基类虚函数，13 的槽号 → 新的
MOVED = {
    14: {210: 213, 211: 214, 237: 267, 238: 268, 241: 245, 242: 273, 243: 274, 244: 275, 245: 253, 249: 285, 262: 240, 263: 241, 264: 242, 265: 243, 270: 299, 296: 325, **{i: i + 2 for i in range(217, 226)}},
    15: {210: 213, 211: 214, 237: 260, 238: 261, 241: 238, 242: 266, 243: 267, 244: 268, 245: 246, 249: 279, 262: 233, 263: 234, 264: 235, 265: 236, 267: 230, 270: 293, 281: 304, 287: 310, 288: 311, 289: 314, 290: 315, 291: 317, 292: 318, 293: 319, 296: 322},
    16: {210: 213, 211: 214, 237: 264, 238: 265, 241: 239, 242: 270, 243: 271, 244: 272, 245: 247, 249: 281, 262: 234, 263: 235, 264: 236, 265: 237, 267: 231, 270: 295, 281: 305, 289: 315, 290: 316, 291: 318, 292: 319, 293: 320},
    17: {210: 214, 211: 215, 237: 278, 238: 279, 241: 241, 242: 284, 243: 285, 244: 286, 245: 250, 249: 295, 262: 235, 263: 236, 264: 237, 265: 238, 267: 232, 270: 309, 281: 319, 289: 330, 290: 331, 291: 333, 292: 334, 293: 335},
}
# 显示基类的字段：(13 偏移, 新偏移, 宽度)
FIELDS = {
    14: [],
    15: [(0xc6c, 0x1088, 1), (0xbd0, 0xf80, 4), (0xbd4, 0xf88, 4), (0xbd8, 0xf8c, 4)],
    16: [(0xc6c, 0x1520, 1), (0xbd0, 0x1418, 4), (0xbd4, 0x1420, 4), (0xbd8, 0x1424, 4), (0xbe1, 0x1451, 1), (0xbe2, 0x1452, 1)],
    17: [(0xc6c, 0x1780, 1), (0xbd0, 0x1670, 4), (0xbd4, 0x1678, 4), (0xbd8, 0x167c, 4), (0xbe1, 0x16a9, 1), (0xbe2, 0x16aa, 1), (0xc79, 0x178f, 1)],
}


def tables(name, kernel, version):
    """[12→13, 13→version] 两份差异表的路径，没算过的同时算。kernel：原机 12.5.8 内核，name 是它的型号（SOURCES12）。"""
    source = Path(__file__), Path(C.__file__), Path(__file__).with_name("native13.py")
    kernel13 = firmware.get(KERNEL13)
    todo = [(f"{name}-12-13", [kernel, kernel13], {"REFRACT_KERNEL12": str(kernel)}, False)]
    if version > 13:
        todo.append((f"13-{version}", [kernel13, C.new(version)], {}, True))
    with ThreadPoolExecutor() as pool:
        return list(pool.map(lambda row: steps.made(__name__, row[0], [*source, *row[1]], *row[2:]), todo))


def first(name):
    """原机 12.5.8 → 13.7：12 是合并式内核，13 在 OSMetaClassBase 插了一个虚函数。"""
    from patches.shared.impl.carry import native13 as facts
    kernel, (ctor, pure) = Path(os.environ["REFRACT_KERNEL12"]), SOURCES12[name]
    return dict(K12_PATH=kernel, K13_PATH=firmware.get(KERNEL13), CTOR12=ctor, CTOR13=_CTOR, PURE12=pure,
                IOSERVICE_N12=167, SLOT_SHIFT=1, KEPT_VSLOTS=facts.KEPT_VSLOTS, FACTS=facts.FACTS)


def second(version, found):
    out = dict(K12_PATH=firmware.get(KERNEL13), K13_PATH=C.new(version), CTOR12=_CTOR, CTOR13=C.CTOR13[version],
               SPLIT_OLD=True, IOSERVICE_N12=168, RENAMED={FB: C.LEGACY},
               REPLACED=frozenset(C.OLD_WIFI if version > 15 else ()))                 # 16、17 的无线框架整个换成旧的，没有对应
    if not found:
        return out
    gone = C.FB_GONE[version]
    kept = siblings.load(found, FB, "IODPController", "IODPDevice", "IOAVController", "IOAVDevice")
    kept[FB].update({**{i: i for i in range(169, 175)}, **MOVED[version]})
    for i in gone:
        kept[FB].pop(i, None)
    for name in ("IOAVController", DP):
        for i in (*C.DP_GONE, 221):
            kept[name].pop(i, None)
        kept[name][220] = 218
    kept[DP].update({276: 270, 293: 286} if version == 14 else {195: 195, 276: 271, 293: 287})
    if version < 16:
        kept["AppleDialogPMU"] = kept["AppleD2207PMU"] = {182: 185, 183: 186}
    else:                                                                              # 前面插了一个取标志的；三个函数新旧逐条看过
        kept.update({name: {172: 173, 173: 174, 174: 175} for name in ("IOSkywalkNetworkInterface", "IOSkywalkEthernetInterface")})
        kept["IOSkywalkEthernetInterface"] |= {187: 191, 188: 193}
    if version == 16:
        kept["IOSkywalkNetworkInterface"] |= {i: i + 8 for i in range(191, 196)}
        kept["IOSkywalkEthernetInterface"] |= {192: 199, 193: 201, 194: 202}
    if version == 15:
        kept.update({"IO80211P2PInterface": {171: 172, 191: 192}, "IO80211VirtualInterface": {171: 172}, "CCLogStream": C.LOG_SLOTS[15][0]})
    fields, known = siblings.load_fields(found), {a for a, *_ in FIELDS[version]}
    fields[FB] = sorted([row for row in fields.get(FB, []) if row[0] not in known] + FIELDS[version])
    return {**out, "KEPT_VSLOTS": kept, "GONE_SLOTS": {FB: set(gone), DP: C.DP_GONE}, "FACTS": fields,
            "MOVED_FIELDS": C.MOVED_FIELDS[version] | {"IOAVController": C.DP_FIELDS, DP: C.DP_FIELDS}}


STEP = os.environ.get("REFRACT_STEP")
if STEP:                                                                               # 当配置用（steps.made 开的子进程）；平时只取 tables
    NAME, A_FAMILIES = f"steps/{STEP}", ("com.apple.driver.ApplePMGR",)
    globals().update(first(STEP[:-6]) if STEP.endswith("-12-13") else second(int(STEP[3:]), os.environ.get("REFRACT_SIBLINGS")))
