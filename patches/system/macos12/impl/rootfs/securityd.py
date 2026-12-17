"""securityd 的 Server 构造时登记休眠通知（IOPowerWatcher：IORegisterForSystemPower），拿不到就
UnixError(EINVAL) → abort；它在 iPad 上拿不到，securityd 起不来，systemkeychain 等跟着 exit(71)。
失败时不抛异常：通知端口换成新分配的空接收端口（照样放进 port set，只是永远收不到休眠通知）。
cave 放在装载命令之后、__text 之前的零区。
"""
import struct

BASE = 0x100000000
REG_CHECK = 0x10001DFA0         # IORegisterForSystemPower 返回后：cbz w0, 抛 EINVAL
REG_CHECK_OLD = 0x34005DE0
GET_PORT = 0x10001DFEC          # bl IONotificationPortGetMachPort（x0 = mPortRef）
GET_PORT_STUB = 0x10009E0CC
ALLOCATE_STUB = 0x10009F02C     # mach_port_allocate
TASK_SELF_GOT = 0x1000BD4A0     # _mach_task_self_
CAVE = 0x100002000


def _b(pc, target, link=False):
    return (0x94000000 if link else 0x14000000) | (((target - pc) >> 2) & 0x3FFFFFF)


def _ldr_lit(rt, pc, target):
    return 0x58000000 | ((((target - pc) >> 2) & 0x7FFFF) << 5) | rt


def securityd(data):
    word = lambda va: struct.unpack_from("<I", data, va - BASE)[0]
    if word(REG_CHECK) != REG_CHECK_OLD or word(GET_PORT) != _b(GET_PORT, GET_PORT_STUB, True) \
            or any(data[CAVE - BASE:CAVE - BASE + 0x40]):
        raise ValueError("securityd 不是 21G115 版本")
    cave = [
        0xB944B3E9,                                 # ldr w9, [sp, #0x4b0]   调用方的 mKernelPort
        0x34000049,                                 # cbz w9, +8
        _b(CAVE + 8, GET_PORT_STUB),                # b IONotificationPortGetMachPort
        0xA9BE7BFD,                                 # stp x29, x30, [sp, #-0x20]!
        0x910003FD,                                 # mov x29, sp
        _ldr_lit(0, CAVE + 20, TASK_SELF_GOT),      # ldr x0, &mach_task_self_
        0xB9400000,                                 # ldr w0, [x0]
        0x52800021,                                 # mov w1, #MACH_PORT_RIGHT_RECEIVE
        0x910063E2,                                 # add x2, sp, #0x18
        0xB9001BFF,                                 # str wzr, [sp, #0x18]
        _b(CAVE + 40, ALLOCATE_STUB, True),         # bl mach_port_allocate
        0xB9401BE0,                                 # ldr w0, [sp, #0x18]
        0xA8C27BFD,                                 # ldp x29, x30, [sp], #0x20
        0xD65F03C0,                                 # ret
    ]
    data[CAVE - BASE:CAVE - BASE + 4 * len(cave)] = struct.pack(f"<{len(cave)}I", *cave)
    struct.pack_into("<I", data, REG_CHECK - BASE, 0xD503201F)                  # 失败照常往下走
    struct.pack_into("<I", data, GET_PORT - BASE, _b(GET_PORT, CAVE, True))


FIXUPS = {"usr/sbin/securityd": securityd}
