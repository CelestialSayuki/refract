"""J71s 20H392 的 D2365 → N66 D2255。所有位置均相对于驱动自己的 Mach-O 节。

对照 N56 的 D2186 适配方式，只在已核实的代码和常量节中等长替换。
保留 iOS 16 的类、虚表、对象字段、缓冲区容量、RTC 和全部跨驱动引用。
"""
from copy import deepcopy
from hashlib import sha256
from struct import pack_into

from patches.device.s8000.impl.kc import pmu_d2255 as native
from patches.device.s8000.impl.kc.matching import PREFIX
from patches.device.t7000.ios15.impl.kc.pmu import table_xrefs, word

DRIVER = "AppleD2365PMU"
PMU = PREFIX + DRIVER
MATCH = "pmu,d2365"
LDO, WAKE = 0x72, 0x54
LDO_REFS = (0x3E58, 0x3EB8, 0x3F20, 0x3FA0, 0x3FDC)
WAKE_REFS = (0x2488, 0x4714)
CURRENT = 0x43C
CURRENT_REFS = (0x85CC,)
TRISTAR_CHANNEL = 0x17
BEFORE = (
    "12956721c5ec46f2c84fecdee337debb9a6d61f608359ca8fcf800118e022561",
    "9d8ece483a4a4ad3ed685038547c15c323cf7dd6f17285a2f8d70e5a94056555",
)
AFTER = (
    "81a888233f18d42ee89ca170f5aa3a4fde172fbaadbf9a7b3fc4305fab9f8df6",
    "f91d266db357793c0e1e2a301176193f0bfd03995e581496d8c03515f9bd1695",
)
WITH_TRISTAR = (AFTER[0], "87734b1291d94716330551dac155c27a909452a574d6fb7af2931271654f3015")

# 指令对 (20H392, 19H422)。两侧的操作码和寄存器相同，只取立即数。
# 包括事件读写、逐字节循环、每次两字节的初始化上界和同一中断向量的四个引用。
EVENTS = (
    (0x03A0, 0x0EB4), (0x03F0, 0x0F04), (0x040C, 0x0F20), (0x0A88, 0x159C),
    (0x0B28, 0x163C), (0x0CF0, 0x1804), (0x132C, 0x1E34), (0x1374, 0x1E7C),
    (0x1B24, 0x268C), (0x1DAC, 0x2A30), (0x1DC8, 0x2A4C), (0x2498, 0x28FC),
    (0x2594, 0x2F58), (0x25BC, 0x2F80), (0x25D4, 0x2F98), (0x3AF8, 0x4514),
    (0x3BD8, 0x45F4), (0x4724, 0x512C),
    (0x0420, 0x0F34), (0x0430, 0x0F44), (0x0438, 0x0F4C), (0x0454, 0x0F68),
)
COPIES = (
    (0x3AA0, 0x44BC), (0x3AA4, 0x44C0), (0x3B88, 0x45A4), (0x3B8C, 0x45A8),
    (0x1A64, 0x2558), (0x1B3C, 0x26A4),
)
# 初始化直接读写 0x964，另外 21 个 GPIO 中前 17 个连续排列，最后 4 个按六字节寻址。
GPIO = (
    (0x06B8, 0x11DC), (0x06E0, 0x1204),
    (0x0694, 0x11B8), (0x0D08, 0x181C), (0x0D3C, 0x1850), (0x0D58, 0x186C),
    (0x0D6C, 0x1880), (0x1B8C, 0x26F4), (0x1D98, 0x2A1C), (0x24CC, 0x2924),
    (0x254C, 0x2F3C), (0x25E8, 0x2FAC), (0x2A20, 0x340C), (0x2A2C, 0x3418),
    (0x2A64, 0x3450), (0x2A84, 0x3470), (0x2A8C, 0x3478), (0x2AC8, 0x34B4),
    (0x4080, 0x4A8C), (0x4094, 0x4AA0), (0x409C, 0x4AA8), (0x415C, 0x4B68),
    (0x4168, 0x4B74), (0x41A4, 0x4BB0), (0x41CC, 0x4BD8), (0x41E8, 0x4BF4),
    (0x41F8, 0x4C04), (0x4234, 0x4C40), (0x49A0, 0x53A8), (0x49D0, 0x53D8),
    (0x49EC, 0x53F4), (0x4A00, 0x5408), (0x5BA8, 0x6564), (0x5E14, 0x67D0),
)
# 主校准值和 0x70..0x78 的九个通道，读取长度以 iOS 16 的字段为准。
CALIBRATION = ((0x0474, 0x0F88), (0x0490, 0x0FA4), (0x04C0, 0x0FD4))
RAILS = ((0x3E4C, 0x4868), (0x3E84, 0x489C))


def _section(k, bundle, segment, name):
    sections = [part for seg in k.ksegments(bundle) if seg["name"] == segment
                for part in seg["sections"] if part["name"] == name]
    if len(sections) != 1:
        raise ValueError(f"{bundle} {segment},{name} 不唯一")
    address, size = sections[0]["addr"], sections[0]["size"]
    return k.offset(address, size), address, k.read(address, size)


def _sections(k, bundle):
    code = _section(k, bundle, "__TEXT_EXEC", "__text")
    const = _section(k, bundle, "__TEXT", "__const")
    return code, const


def _digests(text, const):
    return sha256(text).hexdigest(), sha256(const).hexdigest()


def _refs(sections, ldo, wake, ldo_refs, wake_refs):
    (_, va, code), (_, base, _) = sections
    for offset, expected in ((ldo, ldo_refs), (wake, wake_refs)):
        if tuple(table_xrefs(code, va, base + offset)) != expected:
            raise ValueError(f"PMU 表引用不符：__const+{offset:#x}")


def _map_code(host, source):
    code = bytearray(host)

    def put(offset, value):
        pack_into("<I", code, offset, value)

    for dst, src in EVENTS + COPIES + GPIO + CALIBRATION + RAILS:
        old, new = word(host, dst), word(source, src)
        if (dst, src) in COPIES:
            mask = 0x1FF << 12             # LDUR / STUR
        elif old & 0x7F800000 in (0x52800000, 0x72800000):
            mask = 0xFFFF << 5             # MOVZ / MOVK
        else:
            mask = 0xFFF << 10             # CMP / ADD
        if old == new or (old ^ new) & ~mask:
            raise ValueError(f"PMU 指令不对应：{dst:#x} / {src:#x}")
        put(dst, new)

    # 两次向量复制的尾 16 字节从 +14 改为 +9，栈基址仍用 J71s 的 +0x30 / +0x70。
    for dst, base in ((0x1A60, 0x30), (0x1B40, 0x70)):
        old = word(host, dst)
        if (old >> 12) & 0x1FF != base + 14:
            raise ValueError("事件表栈偏移不符")
        put(dst, (old & ~(0x1FF << 12)) | ((base + native.EVENT_BYTES - 16) << 12))

    # 只取解码至 GPIO21 的结果。上三位即使置位，也不得覆盖有效的低位引脚。
    put(0x151C, 0x2A0903E8)                 # mov w8, w9
    put(0x1520, 0x14000008)                 # b 0x1540
    if code[0x407C:0x40A8] != source[0x4A88:0x4AB4]:
        raise ValueError("GPIO 寄存器映射与 D2255 不符")

    # 两个范围掩码来自原机 _setLDO。清掉 33 轨版本多出的 bit 32。
    code[0x3E6C:0x3E74] = source[0x4888:0x4890]
    put(0x3E74, word(host, 0x3E74) & ~(0xFFFF << 5))
    # 原机对轨 1、5、14、21 写入额外模式寄存器。两个条件分支的相对距离相同。
    # 将原有的 and w23,w23,#1 提前到保存参数处，日志仍读未经截断的 w3。
    put(0x3DFC, 0x12000077)                 # and w23, w3, #1
    put(0x3E1C, 0x2A0303E9)                 # mov w9, w3
    code[0x3EA0:0x3EB0] = source[0x48B8:0x48C8]
    put(0x3EB0, (word(source, 0x48C8) & ~31) | 23)  # tbz w23, #0, 0x3ef4

    # D2255 在睡眠/唤醒时都没有 J71s 对 0xa0b 的读改写。保留各自后续使用的常量。
    for start, end in ((0x1E08, 0x1E50), (0x2438, 0x2480)):
        put(start, word(host, start + 8))
        put(start + 4, 0x14000000 | ((end - start - 4) // 4))
    return code


def _map_tables(host, source):
    const = bytearray(host)
    for dst, src, length in ((LDO, native.LDO, native.RAILS * native.RAIL_SIZE),
                             (WAKE, native.WAKE, native.EVENT_BYTES)):
        const[dst:dst + length] = source[src:src + length]
    return const


def _match(k, bundle):
    entries = k.kexts[bundle]["IOKitPersonalities"]
    driver = bundle.removeprefix(PREFIX)
    if (entries["PMU"]["IOClass"] != driver
            or entries["PMU"]["IOProviderClass"] != "AppleARMIICDevice"
            or entries["PMURTC"]["IOProviderClass"] != driver
            or entries["PMURTC"]["IOClass"] != driver + "RTC"):
        raise ValueError(f"{driver} 主类或 RTC 关系不符")
    return entries["PMU"]["IONameMatch"]


def adapt(kernel, reference):
    """同一份 KC 允许重复执行，拒绝只改了匹配名、代码或表的混合状态。"""
    donor = PREFIX + native.DRIVER
    source = _sections(reference, donor)
    (_, _, src_code), (_, _, src_const) = source
    if _digests(src_code, src_const) != native.DIGESTS or _match(reference, donor) != native.MATCH:
        raise ValueError("D2255 参考驱动与 N66AP 19H422 不符")
    _refs(source, native.LDO, native.WAKE, native.LDO_REFS, native.WAKE_REFS)

    target = _sections(kernel, PMU)
    (text_off, _, text), (const_off, _, const) = target
    _refs(target, LDO, WAKE, LDO_REFS, WAKE_REFS)
    state = (_digests(text, const), _match(kernel, PMU))
    if state not in ((BEFORE, MATCH), (AFTER, native.MATCH)) or donor in kernel.kexts:
        raise ValueError("D2365 驱动版本不符或已被部分修改")
    mapped = state == (AFTER, native.MATCH)
    report = dict(driver=DRIVER, reference=native.DRIVER, match=native.MATCH,
                  rails=native.RAILS, gpio=native.PINS, event_bytes=native.EVENT_BYTES,
                  input_state="after" if mapped else "before")
    data = bytearray(kernel.data)
    if mapped:
        return data, report

    code = _map_code(text, src_code)
    tables = _map_tables(const, src_const)
    if _digests(code, tables) != AFTER:
        raise ValueError("D2255 代码或常量与已核对的输出不符")
    data[text_off:text_off + len(text)] = code
    data[const_off:const_off + len(const)] = tables

    # 限于预链接字典中的唯一直接值，保留其他字符串、IDREF 和 KASLR 数据。
    token = b"<key>IONameMatch</key><string>" + MATCH.encode() + b"</string>"
    if kernel.xml.count(token) != 1 or kernel.xml.count(MATCH.encode()) != 1:
        raise ValueError("无法唯一定位 D2365 的 IONameMatch")
    segment = next(s for s in kernel.segs if s["name"] == "__PRELINK_INFO")
    pos = segment["fo"] + kernel.xml.index(MATCH.encode())
    data[pos:pos + len(MATCH)] = native.MATCH.encode()
    if len(data) != len(kernel.data):
        raise ValueError("PMU 修补改变了内核长度")
    return data, report


def tristar_current(kernel, reference):
    """两个驱动的 adcI 都以通道号减 0x13 为 32 位表下标。只换 N66 接出的通道。"""
    dst = _sections(kernel, PMU)
    src = _sections(reference, PREFIX + native.DRIVER)
    (_, _, text), (offset, _, const) = dst
    (_, _, src_text), (_, _, src_const) = src
    if (_digests(text, const) != AFTER or _match(kernel, PMU) != native.MATCH
            or _digests(src_text, src_const) != native.DIGESTS):
        raise ValueError("TriStar 需要已适配的 D2365 和原机 D2255")
    for ((_, va, text), (_, base, _)), table, refs in (
            (dst, CURRENT, CURRENT_REFS), (src, native.CURRENT, native.CURRENT_REFS)):
        if tuple(table_xrefs(text, va, base + table)) != refs:
            raise ValueError("PMU 电流换算表引用不符")
    index = (TRISTAR_CHANNEL - 0x13) * 4
    before = word(const, CURRENT + index)
    after = word(src_const, native.CURRENT + index)
    if (before, after) != (370, 64):
        raise ValueError("TriStar 电流换算系数与参考版本不符")
    data = bytearray(kernel.data)
    pack_into("<I", data, offset + CURRENT + index, after)
    return data, dict(channel=TRISTAR_CHANNEL, before=before, after=after)


def verify(original, final, mapped, *, standalone=False, tristar=False):
    """移植前比较全部元数据，移植后再次核对保留的驱动、硬件表和 RTC。"""
    code, const = _sections(final, PMU)
    expected = deepcopy(original.kexts[PMU])
    if mapped:
        expected["IOKitPersonalities"]["PMU"]["IONameMatch"] = native.MATCH
    digests = WITH_TRISTAR if tristar else AFTER if mapped else BEFORE
    if (final.kexts[PMU] != expected or PREFIX + native.DRIVER in final.kexts
            or _match(final, PMU) != (native.MATCH if mapped else MATCH)
            or _digests(code[2], const[2]) != digests
            or final.ksegments(PMU) != original.ksegments(PMU)):
        raise ValueError("D2365 代码、常量、类或 RTC 读回不符")
    _refs((code, const), LDO, WAKE, LDO_REFS, WAKE_REFS)
    if standalone:
        info = deepcopy(original.info)
        for item in info["_PrelinkInfoDictionary"]:
            if item["CFBundleIdentifier"] == PMU:
                item.update(expected)
        if info != final.info or original.segs != final.segs:
            raise ValueError("PMU 适配意外改变了其他预链接信息或 Mach-O 布局")
