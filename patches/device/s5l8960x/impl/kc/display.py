"""显示驱动 AppleH6ADBE0：引擎改不了、照着新系统的 AppleH7ADBE0 同一个函数逐条核对过的指令。

交换请求和基类里的当前帧改成紧凑排列后，几张图层数组之间的间距变了，靠“一个基址加固定间距”连着取几张数组的代码要改写；
字幕区域表每项从 0x18 字节变成 0x15（矩形 16、图层号 4、开关 1，不再补齐）。
运行时属性（亮度、抖动、省电等开关）的编号每版都插了新值，写死的编号要换；驱动自己发起交换时在栈上拼的参数也变大了。
"""
from patches.lib.epitaxy import isa
from patches.lib.epitaxy.classes.enums import _move

VERSIONS = (14, 15, 16, 17)
REQUEST_SURFACES = (0x5d0, 0x680, 0x888, 0xa40)                 # 交换请求里的 IOSurface *[3]（旧 0x20）
FRAME_SURFACES = (0xa98, 0xd70, 0x1168, 0x1358)                 # 当前帧里的（旧 0x840）
SOURCE, TARGET = 0x11, (0x41, 0x51, 0x51, 0x51)                 # 交换请求里的源矩形、目标矩形（旧 0x38、0x80）
# 交换请求的状态（旧 0x284）。框架问“状态是不是 3”的函数 14 起收的是请求里内嵌的 IOMFBSwap（请求 +0x10），苹果的调用处都先加 0x10；
# 我们手里是整个请求，直接传过去会读错字段，所以自己写一份
STATE = (0x264, 0x2f4, 0x34c, 0x34c)
ROTATION = (0x1c4, 0x240, 0x244, 0x244)                         # 旧 0xb0
SUBRECTS = (0x71, 0x91, 0x91, 0x91)                             # 每层 4 个矩形（旧 0x1a4）
REGIONS = (0x268, 0x2f8, 0x350, 0x350)                          # 字幕区域表：新提交的（旧 0x288）、合并后的（旧 0x300）
MERGED = (0x2d1, 0x361, 0x3b9, 0x3b9)
REGION = 0x15
PROVIDER = (0xbe0, 0xf50, 0x13e8, 0x1640)                       # 14 起 start_hardware、stop_hardware 不再传设备节点，框架先存在这里（旧 0xba0）
MOVED = (0x80, 0x3f0, 0x8b0, 0xaf0)                             # 显示驱动自己的字段随基类变大整体后移的量


NOW = (245, 238, 239, 241)                                      # 旧槽 241 的新槽号
PANEL_ON = 0xfffffff008217ec8                                   # 原来是自检函数，只从下面停用的那段（0x82163c0～0x8216764）引用，位置拿来放取值函数


# 运行时属性编号：(13 的起始编号, 加多少)。四版框架和 13.7 都有编号→名字的表，按名字对出（17 的名字函数 0x695205c）
PROPERTIES = (
    ((0x0, 0x0), (0x1, 0x1), (0xf, 0x3), (0x18, 0x4), (0x1e, 0x5), (0x44, 0x6), (0x58, 0xd), (0x59, 0x14), (0x5a, 0x20), (0x5b, 0x23), (0x5c, 0x1f), (0x5e, 0x27)),
    ((0x0, 0x0), (0x1, 0x1), (0xf, 0x3), (0x18, 0x4), (0x1e, 0x5), (0x2e, 0x7), (0x44, 0x8), (0x56, 0x9), (0x58, 0x10), (0x59, 0x18), (0x5a, 0x25), (0x5b, 0x28), (0x5c, 0x24), (0x5e, 0x2f)),
    ((0x0, 0x0), (0x1, 0x1), (0xf, 0x3), (0x18, 0x4), (0x1e, 0x6), (0x2a, 0x7), (0x2e, 0xb), (0x33, 0xc), (0x3f, 0xe), (0x43, 0xf), (0x44, 0x13), (0x56, 0x15), (0x58, 0x1c), (0x59, 0x24), (0x5a, 0x31), (0x5b, 0x38), (0x5c, 0x30), (0x5e, 0x45)),
    ((0x0, 0x0), (0x1, 0x5), (0xf, 0xa), (0x18, 0x10), (0x1e, 0x12), (0x2a, 0x14), (0x2e, 0x1c), (0x33, 0x1d), (0x3f, 0x1f), (0x43, 0x20), (0x44, 0x24), (0x56, 0x2b), (0x57, 0x2c), (0x58, 0x38), (0x59, 0x44), (0x5a, 0x51), (0x5b, 0x5b), (0x5c, 0x51), (0x5e, 0x88)),
)
PROPERTY_COUNT = (0x92, 0x9a, 0xb0, 0xf5)
GAMUT, IDLE = 0x5e, 0x61                                        # 三个色域转换位置；空闲检测器（每个两个编号：开关、阈值）。17 多出第六个检测器，A7 只有五个的位置
# mov w, #编号：发布属性、记录开关、查名字
PROPERTY_SITES = (
    0x8210004, 0x8210020, 0x8210034, 0x82100bc, 0x8210104, 0x8210140, 0x821017c, 0x82101b4, 0x82101ec, 0x8210360, 0x82103a8, 0x8210628, 0x8210b24, 0x8210ea0, 0x8212a7c, 0x8212b20,
    0x8212b34, 0x8212b48, 0x8212bb0, 0x8212c34, 0x8212c54, 0x8212df4, 0x8212f50, 0x8219894, 0x8219c78, 0x8219f54, 0x821a060, 0x821a434, 0x821a4b8, 0x821a95c, 0x821bd7c, 0x821bd8c,
    0x821bd9c, 0x821bdac, 0x821bdbc, 0x821bdcc, 0x821bddc, 0x821be14, 0x821c500, 0x821c590, 0x821c5a0, 0x821c9a8, 0x821ca3c, 0x821d424, 0x821d440, 0x821d4e0, 0x821d640, 0x821d6c0,
    0x821d760, 0x821d7e0, 0x821d858, 0x821d8b0, 0x821d8c8, 0x821e814, 0x821fc24, 0x821ee50, 0x8221270, 0x822129c, 0x82212bc, 0x82212d4, 0x82212e0, 0x8221310, 0x822133c, 0x8221368)
# 驱动自己发起交换时在栈上拼的参数：总长、交换号、图层 0 的表面编号、源矩形宽高、目标矩形宽高、两个 1、选项、三号和二号选项的值
PARAMETERS = (
    (0x280, 0x40, 0x44, 0x58, 0xa0, 0xc8, 0xf4, 0xfc, 0xf8),
    (0x318, 0x50, 0x54, 0x6c, 0xcc, 0x104, 0x134, 0x13c, 0x138),
    (0x46c, 0x50, 0x54, 0x6c, 0xcc, 0x104, 0x134, 0x13c, 0x138),
    (0x508, 0x98, 0x9c, 0xb4, 0x114, 0x14c, 0x17c, 0x184, 0x180),
)
# 浮点系数转定点：框架里的小函数，14 起没有了，原样带过来
QUANTIZE = (0x1e602008, 0x1e6c1001, 0x1e7c1002, 0x1e614c41, 0x52800028, 0x9ac12108, 0x9e630102, 0x1e600840, 0x1e602820, 0x0b000028, 0x51000509, 0x9280000a, 0x9ac92149, 0xaa2903e9,
            0x9e630121, 0x1e612000, 0x1e60cc20, 0x9e780009, 0x9ac82148, 0x8a280120, 0xd65f03c0)
QUANTIZE_CALLS = (0x820bbac, 0x820bbcc, 0x820bcb4, 0x820bcd8, 0x820c070, 0x820c0dc, 0x820c144, 0x820c1cc, 0x820c7e0, 0x820c800, 0x820c990, 0x820c9c4)
SPARE = 0x8216788, 0x82179d4                                    # 停用的自检函数，只从 0x82163c0～0x8216764 引用，位置拿来放代码
# 引擎对不上的框架函数（旧 → 四版），用 AppleH7ADBE0 13 → 新版同一函数同一位置的调用对出，再看过反汇编
FRAMEWORK = {
    0x81f8254: (0x68e6db0, 0x681d12c, 0x69af3b0, 0x6944400),    # IOAVHandlerInternalDisplay 的工厂
    0x81facc4: (0x68fa028, 0x6830920, 0x69c5bbc, 0x695c5cc),    # IOMobileFramebufferLegacy 构造
    0x81face8: (0x68fa07c, 0x683096c, 0x69c5c08, 0x695c618),    # 析构
    0x81fc1d4: (0x68fc2f0, 0x6832b80, 0x69c7cd8, 0x695e480),
    0x81fedfc: (0x690164c, 0x683807c, 0x69ce2f8, 0x6964bec),    # 是不是压缩像素格式
    0x820035c: (0x69046d8, 0x683b2b4, 0x69d1798, 0x69680e0),    # 睡眠唤醒通知
    0x8202204: (0x690840c, 0x683f710, 0x69d6264, 0x696d0fc),    # 记下热插拔状态、叫醒中断源
    0x8203a40: (0x690ac2c, 0x6842128, 0x69d8f80, 0x696ff64),
    0x82047e8: (0x690e578, 0x6845e8c, 0x69dcf8c, 0x697449c),    # 取当前矩形
    0x8205de8: (0x68f486c, 0x682ae54, 0x69bf9c0, 0x6956070),
    0x8206180: (0x769b648, 0x76f10f0, 0x771dc80, 0x775a688),    # IOService 析构
    0x81f5e8c: (0x65872ac, 0x6478fbc, 0x6883fd0, 0x679404c),    # AUC：按保护选项查 HDCP
}


def manual(version):
    n = VERSIONS.index(version)
    return {0xfffffff000000000 | a: 0xfffffff000000000 | to[n] for a, to in FRAMEWORK.items()}


def renumber(n, old):
    return old + next(more for start, more in reversed(PROPERTIES[n]) if old >= start)


def immediate(new):
    """add/sub/cmp 换立即数"""
    return lambda word: word & ~(0xfff << 10) | new << 10


def property_site(n):
    def edit(word):
        rd, old = _move(word)
        return movz(rd, renumber(n, old))
    return edit


def dispatch(n, at, reg, first, last, index, extra, back):
    """按编号分派之前：新编号换算成跳转表下标（index(13 的编号)，None 走默认分支）放进 w8。"""
    runs = []
    for old in range(first, last + 1):
        new, to = renumber(n, old), index(old)
        if to is None:
            continue
        if runs and runs[-1][0] + runs[-1][2] == new and runs[-1][1] + runs[-1][2] == to:
            runs[-1][2] += 1
        else:
            runs.append([new, to, 1])
    tail, out = at + 4 * (5 * len(runs) + 1), []
    for new, to, count in runs:
        pc = at + 4 * len(out)
        out += [0x51000000 | new << 10 | reg << 5 | 9, 0x7100001f | count - 1 << 10 | 9 << 5, isa.encode_pc(0x54000008, pc + 8, pc + 20, 19, 5),      # sub w9, wN, #new; cmp w9, #count-1; b.hi
                0x11000000 | to << 10 | 9 << 5 | 8, isa.b(pc + 16, tail)]
    out += [0x12800008, *extra]                                                                                                                       # mov w8, #-1
    return out + [isa.b(at + 4 * len(out), back)]


def spare(n):
    """放进停用代码里的几段：{地址: (None, 指令)}，和各段的入口。"""
    gamut, idle = renumber(n, GAMUT), renumber(n, IDLE)
    less = lambda first, count: [0x51000000 | first << 10 | 8, 0x7100001f | count << 10 | 8 << 5, 0x1a9f27e0, 0xd65f03c0]                             # sub w8, w0; cmp; cset w0, lo; ret
    parts = dict(
        quantize=lambda at: QUANTIZE,
        is_state_3=lambda at: [0xb9400000 | STATE[n] // 4 << 10 | 8, 0x71000d1f, 0x1a9f17e0, 0xd65f03c0],                                               # ldr w8, [x0, #状态]; cmp w8, #3; cset w0, eq; ret
        is_idle=lambda at: less(idle, 10), idle_index=lambda at: [0x51000000 | idle << 10 | 8, 0x53017d00, 0xd65f03c0], idle_kind=lambda at: [0x51000000 | idle << 10 | 8, 0x12000100, 0xd65f03c0],
        is_gamut=lambda at: less(gamut, 3), gamut_index=lambda at: [0x51000000 | gamut << 10, 0xd65f03c0],
        # 四处开关，下标的算法照 13.7 的跳板（开关范围内 13 新增的编号走默认分支）
        pipe=lambda at: dispatch(n, at, 21, 0x1e, 0x54, lambda x: None if x == 0x2a else x - 0x1e - (x > 0x2a), (), 0x8212a58),
        blocks=lambda at: dispatch(n, at, 1, 0xb, 0x1a, lambda x: None if x == 0xd else x - 0xb - (x > 0xd), (), 0x8219f6c),
        clcd=lambda at: dispatch(n, at, 1, 1, 0x13, lambda x: None if x == 0xd else x - 1 - (x > 0xd), (), 0x821a920),
        mobile=lambda at: dispatch(n, at, 1, 0xe, 0x52, lambda x: x if x <= 0x1a or x in (0x28, 0x30, 0x35, 0x52) else None, (0x71009d1f,), 0x821d370),      # 直接用 13 的编号；cmp w8, #0x27
    )
    out, entry, at = {}, {}, SPARE[0]
    for name, make in parts.items():
        entry[name], code = at, make(at)
        out.update({at + 4 * i: (None, w) for i, w in enumerate(code)})
        at += 4 * len(code)
    if at > SPARE[1]:
        raise ValueError("停用代码的位置不够")
    return out, entry


def new_slots(version):
    """“面板亮着吗”（最后一个客户端退出时问）：AppleH7ADBE0 返回自己的开屏标志，这里是旧 0x1109。
    取帧时间戳（旧槽 241）：新框架和 AppleH7ADBE0 从 mach_absolute_time 换成了 mach_continuous_time，用框架的那个函数。"""
    n = VERSIONS.index(version)
    return {(330, 327, 329, 345)[n]: ("own", PANEL_ON), NOW[n]: (0xfffffff0069046b0, 0xfffffff00683b28c, 0xfffffff0069d1770, 0xfffffff0069680b8)[n]}


def add(rd, rn, imm, shift=0):
    return 0x91000000 | shift << 22 | imm << 10 | rn << 5 | rd


def sub(rd, rn, imm):
    return add(rd, rn, imm) | 1 << 30


def indexed(rd, rn, rm, shift):
    """add rd, rn, rm, lsl #shift"""
    return 0x8b000000 | rm << 16 | shift << 10 | rn << 5 | rd


def movz(rd, imm):
    return 0x52800000 | imm << 5 | rd


def load(rt, rn, off):
    """ldr x"""
    if off % 8:
        raise ValueError(f"{off:#x}: 不是 8 的倍数")
    return 0xf9400000 | off // 8 << 10 | rn << 5 | rt


def pair(rt, rt2, rn):
    """ldp w, w, [rn]"""
    return 0x29400000 | rt2 << 10 | rn << 5 | rt


def words(version):
    """{旧地址: (旧指令, 新指令、跳板里的一串，或由旧指令算出新指令的函数)}"""
    n = VERSIONS.index(version)
    surfaces, frame, target, rotation, regions, merged = (x[n] for x in (REQUEST_SURFACES, FRAME_SURFACES, TARGET, ROTATION, REGIONS, MERGED))
    out = {
        # 从对象开头数第几个指针来遍历图层：当前帧（两处）、交换请求
        0x821143c: (0x52802109, movz(9, frame // 8)), 0x8211454: (0xd1041d2a, sub(10, 9, frame // 8 - 1)),
        0x8211d94: (0x52802109, movz(9, frame // 8)), 0x8211db4: (0xd1041d2a, sub(10, 9, frame // 8 - 1)),
        0x8211c3c: (0x321e03e9, movz(9, surfaces // 8)), 0x8211c4c: (0xd1000d2a, sub(10, 9, surfaces // 8 - 1)),
        # verify_swap_hal：x23 = 旋转数组，图层指针在它前后的距离变了
        0x820f4c4: (0xf8570108, (add(8, 8, surfaces - rotation), load(8, 8, 0))),
        # 视频层的宽高，新位置没按 4 对齐，ldp 编不出来
        0x820e01c: (0x294c26a8, (add(9, 21, SOURCE + 0x28), pair(8, 9, 9))),
        0x820e024: (0x29552aa9, (add(10, 21, target + 0x28), pair(9, 10, 10))),
        # 循环里递增的偏移：源矩形、子矩形；目标矩形 = 源矩形 + 固定间距
        0x8213a00: (0x321d0bf8, movz(24, SOURCE)), 0x8213a04: (0x52803499, movz(25, SUBRECTS[n])), 0x8213a30: (0x8b180282, 0x8b180282), 0x8213a34: (0x91012043, add(3, 2, target - SOURCE)),
        # 字幕区域表
        0x821b418: (0x910a726a, add(10, 19, regions + 0x14)), 0x821b428: (0x3841854b, 0x38400400 | REGION << 12 | 10 << 5 | 11),
        0x821b49c: (0x910a7029, add(9, 1, regions + 0x14)), 0x821b4bc: (0x91006129, add(9, 9, REGION)),
        0x821b554: (0x910c0136, add(22, 9, merged)), 0x821b574: (0x910c0260, add(0, 19, merged)), 0x821b578: (0x321d0fe1, movz(1, 5 * REGION)),
        0x821b588: (0x320003ea, add(10, 19, merged)), 0x821b58c: (0x321d07eb, movz(11, REGION)),                  # x10 改作合并表的地址
        0x821b5a4: (0x1acc214c, 0x1acc25ac), 0x821b5a8: (0x6a0d019f, isa.encode_pc(0x3700000c, 0x821b5a8, 0x821b5cc, 14, 5)), 0x821b5ac: (0x54000101, isa.NOP),      # lsr w12, w13, w12; tbnz w12, #0
        0x821b5b0: (0x9bab4d0c, 0x9bab290c), 0x821b5c0: (0xf94009ad, 0xf840d1ad), 0x821b5c4: (0xf901898d, 0xf800d18d), 0x821b5c8: (0x3d80c180, 0x3d800180),
        0x821b5cc: (0x91006129, add(9, 9, REGION)), 0x821b5d0: (0xf101e13f, 0xf100013f | 5 * REGION << 10),
        0x821b5dc: (0x910a226a, add(14, 19, regions)), 0x821b5e0: (0x321d07eb, movz(11, REGION)), 0x821b5e4: (0x3940514c, 0x394051cc),                                # 第二圈的源指针换到 x14
        0x821b5f4: (0x9bab4d0c, 0x9bab290c), 0x821b5fc: (0x3dc00140, 0x3dc001c0), 0x821b600: (0xf940094d, 0xf840d1cd), 0x821b604: (0xf901898d, 0xf800d18d), 0x821b608: (0x3d80c180, 0x3d800180),
        0x821b610: (0x9100614a, add(14, 14, REGION)),
        0x8207e0c: (0x321c07e2, movz(2, 0x70)),                                  # 清零开机画面的格式，结构从 0x30 变成 0x70 字节
        # 自检（只有诊断工具用，平时拒绝）：在栈上按旧布局拼交换参数，新系统的结构不同；一律按没授权处理
        0x8217ec8: (0xd10103ff, movz(8, 0x1109 + MOVED[n])), 0x8217ecc: (0xa90157f6, 0x38686800), 0x8217ed0: (0xa9024ff4, 0xd65f03c0),          # PANEL_ON：ldrb w0, [x0, x8]; ret
        0x82163bc: (0x34001d48, isa.b(0x82163bc, 0x8216764)),
    }
    out |= {0x821ba4c: (0xaa0103f4, (load(1, 0, PROVIDER[n]), 0xaa0103f4)), 0x821cae4: (0xaa0103f3, load(19, 0, PROVIDER[n]))}      # start_hardware、stop_hardware
    # 运行时属性编号
    more, entry = spare(n)
    out |= more | {at: (None, property_site(n)) for at in PROPERTY_SITES}
    out |= {0x8210828: (0x11018908, immediate(renumber(n, IDLE) + 1)), 0x8210894: (0x11018508, immediate(renumber(n, IDLE))), 0x8229a6c: (0x11017a68, immediate(renumber(n, GAMUT))),
            0x8213294: (0x7101ad1f, immediate(PROPERTY_COUNT[n])), 0x8219f90: (0x7100043f, immediate(renumber(n, 1))),
            0x821d374: (0x51003828, 0x51003908), 0x821d3b0: (0x7100d03f, 0x7100d11f), 0x821d3b8: (0x7100a03f, 0x7100a11f), 0x821d3c0: (0x7100c03f, 0x7100c11f),      # 改看 w8（13 的编号）
            0x821d3dc: (0x7100d43f, 0x7100d51f), 0x821d3e4: (0x7101483f, 0x7101491f)}
    out |= {at: (None, isa.b(at, entry[name])) for at, name in ((0x8212a54, "pipe"), (0x8219f68, "blocks"), (0x821a91c, "clcd"), (0x821d36c, "mobile"))}
    out |= {at: (None, isa.bl(at, entry[name])) for at, name in (
        (0x8212978, "is_idle"), (0x8212984, "idle_index"), (0x8212990, "idle_kind"), (0x82129fc, "is_gamut"), (0x8212a08, "gamut_index"), (0x8221c40, "is_state_3"), *((x, "quantize") for x in QUANTIZE_CALLS))}
    # 栈上的交换参数
    size, swap, surface, source, target_size, ones, options, third, second = PARAMETERS[n]
    frame, big = size + 0x1f & ~15, size + 0x23 & ~15
    slot = lambda rt, off: 0xb9000000 | off // 4 << 10 | 31 << 5 | rt                                                                                  # str w, [sp, #off]
    out |= {0x8210b04: (0xd10a03ff, sub(31, 31, frame)), 0x8210b3c: (0x52804f01, movz(1, size)), 0x8210b44: (0xb90107f4, slot(20, 8 + third)), 0x8210b70: (0x910a03ff, add(31, 31, frame)),
            0x8212160: (0xd10a03ff, sub(31, 31, frame)), 0x8212198: (0x52804f01, movz(1, size)), 0x82121a0: (0xb90103f5, slot(21, 8 + second)), 0x8212210: (0x910a03ff, add(31, 31, frame)),
            0x821174c: (0xd10a43ff, sub(31, 31, big)), 0x821175c: (0x52804f01, movz(1, size)), 0x82117f4: (0x910a43ff, add(31, 31, big)),
            0x821180c: (0xb90053e8, slot(8, 0x10 + swap)), 0x8211814: (0xfd006fe0, (add(8, 31, 0x10 + ones), 0xfd000100)), 0x8211824: (0xb90107e9, slot(9, 0x10 + options)),
            0x8211828: (0xb90057e8, slot(8, 0x10 + surface)), 0x8211834: (0x290d27e8, (slot(8, 0x10 + source), slot(9, 0x14 + source))),
            0x8211838: (0x291627e8, (slot(8, 0x10 + target_size), slot(9, 0x14 + target_size)))}
    # IOMFBReporter（逐帧的 IOReport 统计）和寄存器记录缓冲：14 起框架里没有了，苹果挪进了 AppleH7ADBE0。停用：不建对象，查询和打开都答“不支持”
    out |= {at: (None, isa.NOP) for at in (0x8211048, 0x8211064, 0x82110a8, 0x8211100, 0x8211d00, 0x820f774, 0x8212c94, 0x8212c98, 0x8212c9c)}
    out |= {0x82110f4: (None, 0xd2800000), 0x8212c8c: (None, movz(0, 0x2c7)), 0x8212c90: (None, 0x72bc0000), 0x8212cb0: (None, 0xd65f03c0)}
    # verify_swap（A7 的和基类的）：x25 = 目标矩形数组，图层指针和源矩形从它往回数。图层指针改从请求开头取
    for base, request, pointer, element, take, source, x25 in ((0x820e344, 19, 0x820e34c, 0x820e350, 23, 0x820e368, 0x91020279), (0x8215ed8, 1, 0x8215ee0, 0x8215ee4, 23, 0x8215f38, 0x91020039)):
        out |= {base: (x25, add(25, request, target)), pointer: (0x8b150f28, indexed(8, 19, 21, 3)), element: (0xf85a0117, load(take, 8, surfaces)), source: (0xd10122d8, sub(24, 22, target - SOURCE))}
    # Tcon 复位：把整个当前帧（旧 0x840 起 0x290 字节）存到栈上、清零、再恢复；待机画面的缓存（旧 0xbc0 起）整块清零，15 起变长，图层掩码变 8 字节
    start, size = ((0x870, 0x2a0), (0xac0, 0x3c0), (0xe60, 0x4a8), (0x1050, 0x510))[n]
    stack = size + 0x1f & ~15
    out |= {0x821d8f4: (0xd10a83ff, sub(31, 31, stack)), 0x821d900: (0x52805201, movz(1, size)), 0x821d96c: (0x91210274, add(20, 19, start) if start < 0x1000 else (add(20, 19, start >> 12, 1), add(20, 20, start & 0xfff))),
            0x821d974: (0x52805202, movz(2, size)), 0x821d980: (0x52805201, movz(1, size)), 0x821d9c0: (0x52805202, movz(2, size)), 0x821d9e4: (0x910a83ff, add(31, 31, stack))}
    if n:
        mask, layers = (0x250, 0x258, 0x258)[n - 1], (0xf80, 0x1418, 0x1670)[n - 1]
        out |= {0x8211288: (0xb940d908, load(8, 8, mask)), 0x821128c: (0xb90bd008, load(8, 0, layers) & ~(1 << 22)), 0x82109d0: (0xb94bd268, load(8, 19, layers)), 0x82109d4: (0x34000188, 0xb4000188), 0x8210a14: (0x52800501, movz(1, 0x50))}
    if version == 17:                                                             # IOSurface：宽高改成各 8 字节，“是否压缩”是 0x3b1 的第 1 位，颜色空间挪进 0x178 指的共享结构
        for a, old, rt, rn in ((0x820bae4, 0x3947e349, 9, 26), (0x820bddc, 0x3947e128, 8, 9), (0x820be8c, 0x3947e288, 8, 20), (0x820ca40, 0x3947e368, 8, 27), (0x82160bc, 0x3947e348, 8, 26)):
            out[a] = old, (0x39400000 | 0x3b1 << 10 | rn << 5 | rt, 0x53010400 | rt << 5 | rt)      # ldrb; ubfx #1, #1
        out[0x821941c] = 0xfd404a80, (0xbd400000 | 0x58 // 4 << 10 | 20 << 5, 0xb9400000 | 0x60 // 4 << 10 | 20 << 5 | 8, 0x4e0c1d00)      # ldr s0; ldr w8; mov v0.s[1], w8
        out[0x822222c] = 0xaa0003e1, 0x927cf801                                    # 保护选项去掉第 3 位再查 HDCP（and x1, x0, #~8），AppleH7ADBE0 17 新增
        out[0x8213f0c] = 0xb940b668, (load(8, 19, 0x178), 0x39400000 | 0x6a << 10 | 8 << 5 | 8)
    return {0xfffffff000000000 | a: w for a, w in out.items()}
