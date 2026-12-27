"""iOS 16 Telephony 让 N56 以 iPhone 身份走 Mav10/HSIC（dyld shared cache 补丁）。

libTelephonyUtilDynamic _TelephonyRadiosDetermineRadio（0x1937c5368）按 HardwareModel 查表写
sTelephonyProduct/Radio/Vendor；16 的表里删了 N56，落到 0x1937c7170 全部清零 → CommCenter
"unrecognized machine/model" → kNoBaseband。product 枚举跨版本不变（14/15 的 N56 都是 0x11），
这里把查表失败分支改成 N56 自己的 product 0x11、radio 1（16 的 Mav10）、vendor 1（Qualcomm），
sTelephonyHardwareConfig 保留查表前写好的值。

16 按 product 区分的能力里，0x11 落空的几项照 15（19H422，表里仍有 N56）的 N56 返回值固定：
MESA=1、TxPower AntennaFreeSpace=1、MotionAlways=1、Fusing 默认证书 0xcc3153a8、DIAG HSIC 位置
0x4100000（bus 4 port 1，N56 DT usb-ehci2）。TelephonyUtil 的导出函数和 libBasebandCapabilities
（capabilities::bb）各有一份，两边都改；其余按 product 的能力 0x11 与 15 的 N56 一致。

libCommCenterBase GsmRadioPersonality::getHardwareConfiguration 的 product switch 没有 0x11（落到
Unknown）。照 14/15 的做法只在这个调用点换 product：取 0x3f（D21，iPhone 8 Plus 高通版，即本
rootfs 的机型），设备类型因此是 iPhone（Carrier Bundles/iPhone、电话能力按 iPhone）。
"""
import struct

from patches.shared.impl.model import all_models, hw

EDITS = (
    # DetermineRadio 查表失败（0x1937c7170 adrp x9 保留）：原地写 N56 的 product/radio/vendor
    (0x1937c7174, bytes.fromhex("3f310db9494027b03f350db9494027b03f390db91f810db9"),
     bytes.fromhex("2a028052" "2a310db9" "2a008052" "2a350db9" "2a390db9" "76000014")),
    # TelephonyUtil 导出的能力函数
    (0x1937eb448, bytes.fromhex("08314db908850051"), bytes.fromhex("2000805208000014")),   # MESASupported → 1
    (0x193800648, bytes.fromhex("1f390171"), bytes.fromhex("15000014")),   # TxPowerAntennaFreeSpaceConfigSupported → 1
    (0x1938006e0, bytes.fromhex("1f390171"), bytes.fromhex("15000014")),   # TxPowerMotionAlwaysSupported → 1
    (0x193800f4c, bytes.fromhex("883e2790"), bytes.fromhex("1f000014")),   # FusingDefaultCertID → 0xcc3153a8
    (0x1937ee07c, bytes.fromhex("1fe50071"), bytes.fromhex("1f450071")),   # DIAGGetUSBLocationID: cmp #0x39 → #0x11
    # libBasebandCapabilities 的同名能力（dispatch_once block）
    (0x1ae1d7b34, bytes.fromhex("8caf669408840051"), bytes.fromhex("2800805208000014")),   # radio::MESASupported → 1
    (0x1ae1da3b4, bytes.fromhex("6ca56694"), bytes.fromhex("1e000014")),   # fusing::defaultCertID → 0xcc3153a8
    (0x1ae1e26bc, bytes.fromhex("aa846694"), bytes.fromhex("16000014")),   # txpower::antennaFreeSpaceConfigSupported → 1
    (0x1ae1e277c, bytes.fromhex("7a846694"), bytes.fromhex("16000014")),   # txpower::motionAlwaysSupported → 1
    (0x1ae1dea0c, bytes.fromhex("1fe40071"), bytes.fromhex("1f440071")),   # diag::getUSBLocationID: cmp #0x39 → #0x11
    # libCommCenterBase GsmRadioPersonality::getHardwareConfiguration：bl GetProduct → mov w0,#0x3f（D21）
    (0x1f0363e10, bytes.fromhex("a2cbad94"), bytes.fromhex("e0078052")),
    # D21 的 HardwareConfiguration 6 在 GsmRadioPersonality 构造里置 Mav16 标志 +0x1fa → AttachApn 工厂选
    # Mav16QMIAttachApnCommandDriver，Mav10 回 QMI_ERR_INVALID_QMI_CMD → "Failure to Push" 软重启循环（BBError）。
    # 只清这一位：strb w9,[x19,#0x1fa] → strb wzr（15/12-01 的 legacy QMIAttachApnCommandDriver 推送成功）。
    (0x1f0364bb8, bytes.fromhex("69ea0739"), bytes.fromhex("7fea0739")),
    # 构造函数开头给所有配置写 +0xb0/+0xb1 = 1（strh w9=0x101,[x23=this+0xa0,#0x10]），Mav10 的配置 4 在自己的
    # 分支里清零，配置 6 不清。+0xb0 由 QMIActivationCommandDriver::create 读：1 → QMIMav13ActivationCommandDriver，
    # Mav10 回 QMI_ERR_ENCODING → postponement kError → Setup 激活报 BBError。+0xb1 是同组的基带设置驱动开关。
    # 两个都按 Mav10 取 0；+0x166（isAbleToMakeCalls）等 iPhone 能力字段仍是 D21 的值。
    (0x1f03645c4, bytes.fromhex("e9220079"), bytes.fromhex("ff220079")),
    # 16 CommCenter 在 carrier bundle 推送里发的新 QMI 命令（PLMN 列表 push / CRC 校验 / WiFi 网络信息）
    # Mav10 12.5.8 固件不支持，回 QMI_ERR_INVALID_QMI_CMD (0x47)，文件事务汇总成 kTransactionFailed →
    # kBasebandWillBeReset → 每 15 秒左右 SoftReset 一次（N61 实测，sim-fix6.log）。
    # 把响应处理里的错误码读改成 mov 0，走成功分支；libCommCenterMCommandDrivers（.31 缓存）
    (0x1f1997178, bytes.fromhex("740640b9"), bytes.fromhex("14008052")),   # PLMN 列表 push: ldr w20,[x19,#4] → mov w20,#0
    (0x1f1a301c8, bytes.fromhex("340440b9"), bytes.fromhex("14008052")),   # 同上: ldr w20,[x1,#4] → mov w20,#0
    (0x1f199645c, bytes.fromhex("950640b9"), bytes.fromhex("15008052")),   # PLMN 列表 CRC: ldr w21,[x20,#4] → mov w21,#0
    (0x1f1a2fe50, bytes.fromhex("340440b9"), bytes.fromhex("14008052")),   # CRC: ldr w20,[x1,#4] → mov w20,#0
    (0x1f19ec868, bytes.fromhex("350440b9"), bytes.fromhex("15008052")),   # 发 WiFi 网络信息: ldr w21,[x1,#4] → mov w21,#0
    (0x1f19ec900, bytes.fromhex("680640b9"), bytes.fromhex("08008052")),   # WiFi 结果标志: ldr w8,[x19,#4] → mov w8,#0
)


# N61（iPhone 6）与 N56（6 Plus）共用同一代 Mav10 基带、同一高通 vendor、同一 radio group
# （见 ios14/impl/rootfs/baseband_product.py 注释：radio 2 = N56/N61/N69 同组）。
# 本补丁的 EDITS 全部作用在 D20(iPhone 8) 的 iOS16 cache 上——那份 cache 里根本没有 N61
# 表项，走的是"查表失败分支强制写值"，所有 product 相关能力判断也被固定成常量。
# 因此 N61 直接复用 N56 的整套值：product 0x11 / radio 1 / vendor 1，getHardwareConfiguration
# 仍换成 D21 的 0x3f（rootfs 就是 D20/D21 的，设备类型必须认成 iPhone 才给电话能力）。
# 唯一机型差异是 DIAG HSIC 的 USB 位置（N56=0x4100000），只影响 USB 诊断，不影响激活；
# 真机 12.5.8 的对应值待后续从 N61 原生 cache 取出再细化。
READY_MODELS = tuple(m for m in all_models() if hw(m).TELEPHONY_16_READY)


def _model_values_ready(model):
    """N56/N61 共用 Mav10 基带与整套 product 值，均可打；其他机型拒绝套错值。"""
    if model not in READY_MODELS:
        raise NotImplementedError(
            f"telephony: {model} 的机型值尚未确定（现支持 {READY_MODELS}），拒绝打半套补丁")


def file_edits(data, model="N56"):
    _model_values_ready(model)
    """给一个子缓存文件的字节，返回落在它映射里的 [(文件偏移, 旧, 新)]。"""
    off, count = struct.unpack_from("<II", data, 0x10)
    maps = [struct.unpack_from("<QQQ", data, off + 32 * i) for i in range(count)]
    out = []
    for va, old, new in EDITS:
        for address, size, fileoff in maps:
            if address <= va and va + len(old) <= address + size:
                pos = fileoff + va - address
                out.append((pos, old, new))
    return out


def apply(data, model="N56"):
    """在 bytearray 上打补丁（已打过的跳过），返回打了的条数。"""
    _model_values_ready(model)
    done = 0
    for pos, old, new in file_edits(data, model):
        cur = bytes(data[pos:pos + len(old)])
        if cur == new:
            continue
        if cur != old:
            raise ValueError(f"dyld cache {pos:#x}: 内容不是预期的原指令")
        data[pos:pos + len(new)] = new
        done += 1
    return done
