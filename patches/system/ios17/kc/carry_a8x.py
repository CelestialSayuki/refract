"""J81 往 tvOS 17.6.1 内核搬（离线搬了一部分）。旧内核和 iOS 16 那份相同，接收者类型直接沿用；槽号对应要按 17 重推。"""
from patches.shared.kc.carry.kernels import CTOR13 as _NEW_CTOR
from patches.system.ios16.kc import carry_a8x as _16

NAME = "j81-tvos17"
SPLIT_OLD = True
KALLOC_FLAGS = _16.KALLOC_FLAGS
K12_PATH, CTOR12, IOSERVICE_N12 = _16.K12_PATH, _16.CTOR12, _16.IOSERVICE_N12
K13_PATH = "j42d-21M80/kernel.raw"
CTOR13 = _NEW_CTOR[17]
NATIVE = "j71b-21H472/kernel.raw"            # iPad 6 的 17.7.12，里面有同版本的原生音频、传感器等驱动
NATIVE_AS = {"com.apple.driver.AppleCS42L81Audio": "com.apple.driver.AppleCS42L83Audio"}
ORDER, SAME_AS, KEPT_IN, SITE_SEEDS = _16.ORDER, _16.SAME_AS, _16.KEPT_IN, _16.SITE_SEEDS
FIELD_SEEDS = {k: v for k, v in _16.FIELD_SEEDS.items() if v != "IOMFBSwapIORequest"}     # 17 的请求字段映射还没做
SETTLED = {a: why for a, why in _16.SETTLED.items() if "15、16 相同" not in why and why != "同上"}

# 自动匹配认不准、逐个对照过代码的
MANUAL = {
    0xfffffff006324cc4: 0xfffffff0065beda8,                        # AppleSEPManager：转发给“端点在不在”，前后邻居和转发目标都对得上
    0xfffffff00665794c: 0xfffffff0069e2924,     # IOAccelEventMachineFast2 构造：写进去的虚表是同名类的
    0xfffffff006324ccc: 0xfffffff0065bedb0,     # AppleSEPManager 连着的一串转发函数，按转发目标逐个比过（中间新加了三个，不能按次序）
    0xfffffff006324cd4: 0xfffffff0065bedb8,
    0xfffffff005caa2b0: 0xfffffff0064c6608,     # IOAudio2Family "stream ID"
    0xfffffff005c41ec4: 0xfffffff0067ca424,     # RTBuddy
    0xfffffff00614476c: 0xfffffff005efc8e0,     # IOUSBDeviceFamily；以下和 16.6 → 17.6.1 原版对照的结果一致
    0xfffffff005bbc3a8: 0xfffffff005d684f8,
    0xfffffff005f34038: 0xfffffff0069b1038,
    0xfffffff005b27d0c: 0xfffffff005c4b958,
    0xfffffff00612c47c: 0xfffffff006d355c0,
}

# 当前帧的每层参数（四层，每层 16 字节）。17.6.1 自带的 AppleH7ADBE0 把偏移放进寄存器，自动对照收不到：0x6ab2748、0x6aaf5e4、0x6aaf5e8。0xac0 是数组前一字节，代码拿它当基址再取图层指针（0xd70→0x1358）
FACTS = {"IOMobileFramebufferLegacy": [(0xac0, 0x1050, 2), (0xb01, 0x1091, 1), (0xb0d, 0x109d, 1)]}
