"""J72：原机末代内核（12.5.8）直接搬到更新的内核，不经过 13.7 的合成内核。

事实分两层：
- 来源事实：关于 12 那些驱动代码本身的（接收者类型等），就是 native_source.py，按 12 地址写；
- 目标事实：common.py、display.py 里那些，加上 kernel_functions.py（内核函数在新内核里是哪个）。地址是 12 的，槽号和偏移写的是 13 的，
  这里按 12→13 的版本差异表（versions.py 生成）换回 12 的。
"""
from core import firmware
from core.target import device
from patches.device.s5l8960x.kc import board, common as C, kernel_functions
from patches.shared.kc.carry import kernels, versions
from patches.device.s5l8960x.kc import display, native_calls, native_shared, native_wifi
from patches.device.s5l8960x.kc import native_source as source
from patches.lib.kernel.image import Kernel
from patches.lib.epitaxy.classes import matching, steps

AMP = "com.apple.driver.AppleMAX98711Amp"
DP, DPTX, FB = C.DP, C.DPTX, C.FB
# 版本差异表里没有、近亲作证定出来的基类槽（12 的槽号）
KEPT = {14: {FB: {208: 258}}, 15: {FB: {208: 251}}, 16: {FB: {208: 253}}, 17: {FB: {208: 264, 338: 346}}}
# 12 的 IOSurface 虚函数 → 新内核里成了普通函数的（两段链漏了：IOAcceleratorFamily 0x8717d44 的接收者当时没推出来）
SURFACE = {14: {50: 0xfffffff00608252c}, 15: {50: 0xfffffff005ef7228}, 16: {50: 0xfffffff00670e738}, 17: {50: 0xfffffff006684e28}}
# 15 的 IO80211Controller 改从新虚函数 getWorkQueue 取工作循环（14 是 IOService::getWorkLoop），基类那份返回的字段只有新驱动会填，
# 旧驱动会拿到空指针，start 里就崩：用旧驱动自己的 getWorkLoop 顶上
WORK_QUEUE = {15: {"AppleBCMWLANCore": {250: ("own", 0xfffffff007ff2dc0)}}}
# 改省电状态：common.py 里是照抄 13.7 的前 11 条。12 的取字段和虚槽都差 8，不能照抄 12，这里直接写 13.7 那几条
POWER_STATE = (0x394b8008, 0x6b08003f, 0x54000041, 0xd65f03c0, 0x390b8001, 0xf9400008, 0xf942c103, 0x52800081, 0x72bfe001, 0xd2800002, 0xd61f0060)


PTMF = "__ZN15OSMetaClassBase9_ptmf2ptfEPKS_MS_FvvEm"                                     # 最后一个参数的类型各版不同


slot, offset = versions.slot, versions.field


LATER = "STEPS", "GONE_SLOTS", "GRAFTS", "DIRECT", "INTERFACES", "INNER_FIELDS", "MOVED_FIELDS", "FIELD_SEEDS"


def later(version, table):
    """要等版本差异表的几项。"""
    found, zero = steps.load(table()), C.DP_ZERO[version]
    gone = {cls: set(rows) for cls, rows in found.get("gone", {}).items()}                    # 版本差异里删掉的，加上人工登记的
    for cls, rows in {FB: C.FB_GONE[version], DP: C.DP_GONE}.items():
        gone.setdefault(cls, set()).update(slot(cls, s) for s in rows)
    for cls, rows in KEPT.get(version, {}).items():                                            # 差异表看着像删了，其实挪走了
        gone.get(cls, set()).difference_update(rows)
    direct = {**{("IOSurface", slot("IOSurface", s)): a for s, a in C.SURFACE[version].items()}, **{("IOSurface", s): a for s, a in SURFACE.get(version, {}).items()},
              ("IOSurfaceRoot", slot("IOSurfaceRoot", 172)): C.LOOKUP[version],
              (DPTX, slot(DP, 183)): zero, (DPTX, slot(DP, 186)): zero, (DPTX, slot(DP, 285)): C.DP_LANES}
    if version in C.LOG_SLOTS:                                                                 # 成了普通函数；其余槽号在版本差异表里
        direct["CCLogStream", slot("CCLogStream", 178)] = C.LOG_SLOTS[version][1]
    native_calls.amend(found, gone, direct, version)
    target = steps.slot_map(found["slots"][DP])
    grafts = {b: {**g, "slots": {cls: {target[slot(DP, j)]: at for j, at in rows.items()} for cls, rows in g["slots"].items()}} for b, g in source.GRAFTS.items()}
    return dict(
        STEPS=found, GONE_SLOTS=gone, GRAFTS=grafts, DIRECT=direct,
        INTERFACES={DP: {at: {i: slot(DP, s) for i, s in rows.items()}
                         for at, rows in {0x88: {2: 198, 3: 197, 7: 240}, 0x128: {4: 285, 7 if version < 16 else 8: 283}}.items()}},
        INNER_FIELDS={cls: {offset(cls, a): to for a, to in rows.items()} for cls, rows in C.INNER[version].items()},
        MOVED_FIELDS={cls: [(offset(cls, a), b, w) for a, b, w in rows]
                      for cls, rows in (C.MOVED_FIELDS[version] | {"IOAVController": C.DP_FIELDS, DP: C.DP_FIELDS}).items()},
        FIELD_SEEDS={**source.FIELD_SEEDS, **{(cls, offset(cls, off)): v for (cls, off), v in C.SWAP.items()}, **native_calls.FIELD_SEEDS},
    )


def facts(version):
    """16 起的底座没有 mini 2 的功放驱动：那几台整套从自己的内核搬，登记的地址换成它的（board.py）。"""
    if version < 16 or device(source.BOARD)["amp"] != "cs35l19":
        return tables(version)
    mine = source.PERSONALITY_SOURCE
    out, move = tables(version, mine), board.Moved(firmware.get(source.K12_PATH), firmware.get(mine))
    names, rest = out.pop("LATER")
    out["RECEIVER_SEEDS"].pop(AMP)                                                            # J72 的功放，这里没有
    out["WORDS"] = board.words(out["WORDS"], move)
    change = lambda values: {k: board.moved(v, move, move.first) for k, v in values.items()}
    out = change(out)
    out["MANUAL"] |= board.FUNCTIONS[version]
    return out | dict(NAME=f"{source.BOARD}-ios{version}-native", K12_PATH=mine, PERSONALITY_SOURCE=None, ORDER=board.with_amp(out["ORDER"]),
                              LATER=(names, lambda: change(rest())))


def tables(version, old=source.K12_PATH):
    out = {k: v for k, v in vars(source).items() if k.isupper()}
    merge = lambda name, more: out.__setitem__(name, {**out.get(name, {}), **more})
    zero = C.DP_ZERO[version]
    same = {k: v for k, v in C.SAME_AS.items() if version < 16 or "WLAN" not in k}
    matching.ahead(K12_PATH=old, K13_PATH=C.new(version), VIRTUAL=source.VIRTUAL, SAME_AS=same,
                   REPLACED=frozenset(kernels.OLD_WIFI if version > 15 else ()))              # 等差异表的工夫先把函数配起来
    table = versions.table("ipad4", firmware.get(source.K12_PATH), version)
    out.update(
        NAME=f"j72-ios{version}-native", K13_PATH=C.new(version), CTOR13=C.CTOR13[version], DEEP_NEW=True,
        LATER=(LATER, lambda: later(version, table)), KEPT_VSLOTS=KEPT.get(version, {}), FACTS={},
        RENAMED={FB: C.LEGACY}, SAME_AS=same,
        ORDER=[b for b in source.ORDER if b != AMP],                   # 14 起用底座内核自带的
        ADDED_PROPERTIES={"com.apple.driver.AppleD2089PMU": {"PMU": {"IOPMUPrimary": 1}}},            # watchdogd 按它找电源芯片，找不到就崩
        NEW_SLOTS={DP: {191: zero}, "AppleDisplayPipe": display.new_slots(version), **WORK_QUEUE.get(version, {})},
        WRITTEN={a: POWER_STATE if isinstance(x, int) else x for a, x in C.WRITTEN.get(version, {}).items()},
        HOOKS=C.HOOKS.get(version, {}),
        INLINE=C.INLINE.get(version, {}), WORDS=display.words(version),
    )
    merge("CODE_EDITS", {b: {**source.CODE_EDITS.get(b, {}), **rows} for b, rows in C.CODE_EDITS[version].items()})
    merge("SETTLED", C.CALLBACKS)
    merge("LOAD_SEEDS", C.LOADS)
    merge("SITE_SEEDS", {**C.SITES, **C.DP_SITES, **C.WIFI})
    merge("CALL_SEEDS", {0xfffffff00820f708: "AppleDisplayPipe"})
    receivers = {b: dict(v) for b, v in out["RECEIVER_SEEDS"].items()}
    mine = receivers.setdefault(C.ADBE, {})
    for f in C.REQUEST_ARGS:
        mine[f] = {**mine.get(f, {}), 1: C.REQUEST}
    mine[0xfffffff00821125c] = {1: "IOSurface"}
    mine[0xfffffff00821472c] = {0: "AppleDisplayPipe"}
    mine[0xfffffff008215eac] = {**mine.get(0xfffffff008215eac, {}), 0: "AppleDisplayPipe"}
    out["RECEIVER_SEEDS"] = receivers
    names = Kernel(C.new(version)).symbols()
    out["MANUAL"] = {**source.MANUAL, **kernel_functions.found(version, {**{PTMF: a for n, a in names.items() if n.startswith(PTMF[:-1])}, **names}), **C.MANUAL.get(version, {}), **display.manual(version)}       # 整数键：旧函数 → 新内核里的函数
    native_calls.apply(out, version)
    if version > 15:
        native_wifi.apply(out, version)
        native_shared.apply(out, version)
    return out
