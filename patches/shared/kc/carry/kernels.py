"""各版原版内核之间的事实（类的槽号、字段、构造函数），搬驱动的几个芯片共用；只和内核版本有关，和机型无关。"""
from core import firmware

FB, LEGACY = "IOMobileFramebuffer", "IOMobileFramebufferLegacy"
NEW = {13: "j96-17H35", 14: "j96-18H17", 15: "j96-19H422", 16: "j42d-20M73", 17: "j42d-21M80"}


def new(version):
    """目标内核。"""
    return firmware.get(f"{NEW[version]}/kernel.raw")

CTOR13 = {13: 0xfffffff0075b846c, 14: (0xfffffff007636bb0, 0xfffffff0076373ec), 15: (0xfffffff007687bb8, 0xfffffff0076882d4), 16: (0xfffffff0076a2d88, 0xfffffff0076a3748), 17: (0xfffffff0076de040, 0xfffffff0076de9d4)}

# 16、17 的无线框架是另一套：IO80211Interface 只剩空壳（17 删了）、IO80211P2PInterface 删了，控制器只认 Skywalk 网卡，旧驱动接不上。
# 所以连 12.5.8 的 IO80211Family 和 corecapture 一起搬，换掉新的（新的只有 A8 的 Wi-Fi 驱动在用）；用户态那边见 docs/j72/15-17.md
OLD_WIFI = ["com.apple.driver.corecapture", "com.apple.iokit.IO80211Family"]

# 换帧：交换请求和基类里的当前帧都改成紧凑排列，次序也变了。旧框架 0xfffffff0066861ec 把请求逐项拷进当前帧，新框架同一函数（-O0）逐句对应：
# 14 0xfffffff0069069f0、15 0xfffffff00683dc60、16 0xfffffff0069d4534、17 0xfffffff00696b224。步长都没变；15 起由 3 层变 4 层，前 3 层含义相同
# (请求旧偏移, 当前帧旧偏移, 宽度, 请求新偏移 14～17, 当前帧新偏移 14～17)
REQUEST = "IOMFBSwapIORequest"
LAYERS = [
    (0x20, 0x840, 24, (0x5d0, 0x680, 0x888, 0xa40), (0xa98, 0xd70, 0x1168, 0x1358)),        # IOSurface *[3]
    (0x38, 0x858, 48, (0x11, 0x11, 0x11, 0x11), (0x871, 0xac1, 0xe61, 0x1051)),             # 矩形
    (0x80, 0x9a0, 48, (0x41, 0x51, 0x51, 0x51), (0x8a1, 0xb01, 0xea1, 0x1091)),             # 矩形
    (0x68, 0x984, 12, (0x1a0, 0x214, 0x214, 0x214), (0xa00, 0xcc4, 0x1064, 0x1254)),
    (0x74, 0xc60, 12, (0x1b8, 0x230, 0x234, 0x234), (0xce0, 0x1078, 0x1510, 0x1770)),       # float
    (0xb0, 0x978, 12, (0x1c4, 0x240, 0x244, 0x244), (0x9f4, 0xcb4, 0x1054, 0x1244)),
    (0xc0, 0x9d0, 24, (0x5a0, 0x640, 0x7f8, 0x9b0), (0xab0, 0xd90, 0x11b8, 0x13a8)),
    (0xd8, 0x9e8, 4, (0x1d0, 0x250, 0x258, 0x258), (0xa80, 0xd48, 0x10f0, 0x12e0)),         # 15 起元素变成 8 字节，只登记第 0 个
    (0xe8, 0x9f8, 24, (0x5b8, 0x660, 0x868, 0xa20), (0xac8, 0xdb0, 0x1228, 0x1418)),
    (0x100, 0x990, 16, (0x151, 0x1b1, 0x1b1, 0x1b1), (0x9b1, 0xc61, 0x1001, 0x11f1)),
    (0x198, 0x888, 12, (0x164, 0x1c4, 0x1c4, 0x1c4), (0x9c4, 0xc74, 0x1014, 0x1204)),
    (0x1a4, 0x894, 192, (0x71, 0x91, 0x91, 0x91), (0x8d1, 0xb41, 0xee1, 0x10d1)),           # 每层 0x40
    (0x264, 0x964, 16, (0x141, 0x1a1, 0x1a1, 0x1a1), (0x9a1, 0xc51, 0xff1, 0x11e1)),
    (0x274, 0x954, 16, (0x131, 0x191, 0x191, 0x191), (0x991, 0xc41, 0xfe1, 0x11d1)),
    (0x3cc, 0x974, 1, (0x1af, 0x228, 0x228, 0x228), (0xa0f, 0xcd8, 0x1078, 0x1268)),
    (0x378, 0xa8c, 4, (0x33c, 0x3cc, 0x424, 0x424), (0xa8c, 0xd68, 0x1160, 0x1350)),
]

# 交换请求的链表（+0x10 next、+0x18 prev）：AppleH7ADBE0 摘链表同一段代码
LINK = (0x630, 0x728, 0x968, 0xb90)

# 开机画面的格式：旧 0xc30 {格式, 平面数, 每像素字节[2], 行字节[2], 平面偏移[2], 基址, …} 共 0x30 字节，新的 0x70 字节 {格式, 平面数, 每像素字节[3], 行字节[3], 平面偏移[3], +0x30 基址（8 字节）[3], …}
# AppleH7ADBE0 启动时往里填（14 0xfffffff006d10268、17 0xfffffff006a9b630）
SPLASH = (0xc70, 0x1008, 0x14a0, 0x1700)

# IOSurface 自己的字段，按取值函数一一对应：编号、宽、高、像素格式、平面数、颜色空间（0xb4）、是否压缩。17 的后两项和宽高连读在 display.py 里改
SURFACE_FIELDS = {v: [(0xc, 0xc, 4), (0x90, 0x90, 8), (0xa4, 0xa4, 4), (0xb0, 0xb0, 8), (0x1f8, 0x200 if v == 16 else 0x1f8, 1)] for v in (14, 15, 16)}
SURFACE_FIELDS[17] = [(0xc, 0x10, 4), (0x90, 0x58, 4), (0x94, 0x60, 4), (0xa4, 0x80, 4), (0xb0, 0x98, 4)]
MOVED_FIELDS = {v: {REQUEST: [(0x10, LINK[n], 8), (0x18, LINK[n] + 8, 8), (0x168, (0x230, 0x2c0, 0x318, 0x318)[n], 4), (0xe4, (0x1ac, 0x224, 0x224, 0x224)[n], 3), (0x190, (0x25c, 0x2ec, 0x344, 0x344)[n], 4),
                              (0x380, (0x5e8, 0x6a0, 0x8a8, 0xa60)[n], 24), *((a, x[n], w) for a, _, w, x, _ in LAYERS)],
                    "IOSurface": SURFACE_FIELDS[v], FB: [(0xc6f, 0x8c, 1), (0xa14, (0xa15, 0xcdd, 0x1081, 0x1271)[n], 0x78), *((0xc30 + a, SPLASH[n] + b, w) for a, b, w in ((0, 0, 4), (4, 4, 4), (8, 8, 8), (0x10, 0x14, 8), (0x20, 0x30, 4))), *((b, y[n], w) for _, b, w, _, y in LAYERS)]} for n, v in enumerate((14, 15, 16, 17))}

def between(old, new):
    """15 起任意两版之间交换请求、显示基类挪了位置的字段（驱动整段搬运时用）：{类: [(旧偏移, 新偏移, 宽度)]}。"""
    a, b = old - 14, new - 14
    request = [(LINK[a], LINK[b], 8), (LINK[a] + 8, LINK[b] + 8, 8)]
    request += [(x[a], x[b], w) for x, w in (((0x230, 0x2c0, 0x318, 0x318), 4), ((0x1ac, 0x224, 0x224, 0x224), 3), ((0x25c, 0x2ec, 0x344, 0x344), 4),
                                            ((0x5e8, 0x6a0, 0x8a8, 0xa60), 24))]
    request += [(x[a], x[b], w) for _, _, w, x, _ in LAYERS]
    request += [(0x278, 0x2d0, 0x154)] if (old, new) == (15, 16) else []     # 层掩码到字幕区域表这一段整体平移
    frame = [((0xa15, 0xcdd, 0x1081, 0x1271)[a], (0xa15, 0xcdd, 0x1081, 0x1271)[b], 0x78)]
    frame += [(SPLASH[a], SPLASH[b], 0x70)]
    frame += [(y[a], y[b], w) for _, _, w, _, y in LAYERS]
    return {REQUEST: sorted(set(request)), LEGACY: sorted(set(frame))}


# CCLogStream 15 起少一个虚函数：旧槽 178（取控制台级别）成了普通函数。逐个对过函数内容（设的属性名都一样）
LOG_SLOTS = {15: ({**{i: i for i in range(168, 178)}, 179: 178, 180: 179, 181: 180, 182: 181}, 0xfffffff005a9daf0)}

# 显示接口控制器（内屏 eDP），和同基类的 AppleANXDPTXController 新旧两份并排核对。14 起：
# - 181～187、234～236 音频命令队列挪出控制器（内屏没有音频；问命令数的地方只打日志，完成命令要先有命令才会走到）
# - 219、274、275 链路保护类型和展频频率的存取，删了；193→191 链路保护上限变成纯虚，A7 的控制器从来返回 0
# - 220 和 221 合成 218
# - 设电源 198、链路速率 283、通道数 285 挪到基类内嵌的两个接口对象上，框架写完面板的 DPCD 0x100/0x101 从那里回调
DP = "IODPController"
DP_GONE = {184, 187, 198, 219, 235, 236, 274, 275, 283, 285}
FB_GONE = {14: (280,), **dict.fromkeys((15, 16, 17), (*range(218, 226), 280))}      # 显示基类删掉的虚函数（13 的槽号）
DP_FIELDS = [(0xf0, 0x100, 8), (0x120, 0x98, 0x24)]                                # 事件日志；最后一段（0x140 是调试开关）


# 以下是 12.5.8 → 13.7
# 保留基类的 12→13 虚槽，自动对齐配错或配不出，逐个对照两边槽函数代码核实的（自动推得出的不写）。改写侧（槽偏移）与虚表重建侧（重写函数放哪个槽）共用。
KEPT_VSLOTS = {
    "IOMobileFramebuffer": {270: 229, 335: 296, 336: 299},
    "IO80211Controller": {254: 255, 258: 261, 280: 284, 286: 294},      # 13 的 262 是新增的 SkywalkRequest
    "IOGraphicsAccelerator2": {191: 192},
    "IOAccelFIFOChannel2": {25: 26},
    "IOUSBHostIOSource": {31: 32},                          # io() 异步/同步；13 在 33 插了带时间戳的重载，32 起 +3（按完成回调存进请求结构的位置区分）
    "IOUSBHostPipe": {30: 31, 31: 32},
    "IODPDevice": {280: 283},                               # 13 在 282 插了一个
}

# 两边没有配上的函数访问、票推不出来的字段：{类: [(12 偏移, 13 偏移, 宽度)]}
FACTS = {
    "IOGraphicsAccelerator2": [(0x1dc, 0x1f0, 4), (0x1e0, 0x1f4, 4),    # gartMapIn/OutBytesPerSample：写性能统计的函数里按字符串键对照
                               (0xbb4, 0xc2c, 4)],                      # 紧跟 0xbb0→0xc28 的同一组计数
    "AppleARMRTC": [(0xdc, 0xe4, 4)],                                   # 12 的 AppleD2089PMURTC 与 13 的 AppleD2207PMURTC 同一个函数对照
    "IOAccelCommandQueue2": [(0x560, 0x5a0, 8)],                        # 0x530–0x558 一段的末尾，13 删的是它后面的 0x568
}
