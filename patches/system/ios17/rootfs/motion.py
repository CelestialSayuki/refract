"""17 的 locationd 改哪里，做法见 system/ios16/rootfs/motion.py；传输层是同一份 oscar_cl.c（-DLOCATIOND17）。

这里只有与机型无关的改动，J81 这样 17 还认得的机型只要这些。
"""
from patches.lib.epitaxy import isa
from patches.system.ios16.rootfs import motion

BASE = 0x100000000
BSS_HEADER, FACTORY_SLOT = 0xF00, 0x102388670      # __bss 节头、末尾补的 8 字节
FACTORY = 0x100CD581C                               # CLMotionCoprocessorInterface::create：caps & 3 那条分支
FACTORY_DONE, FACTORY_STORE = 0x100CD5934, 0x100CD592C
GESTURE = 0x1010B4A44                               # CLGestureService 取值函数（只在能力位 2 时创建）
REGISTER, UNREGISTER = 0x1000AAF30, 0x1000AA9E8
ONCE, ONCE_PREDICATE, ONCE_BLOCK, INSTANCE = 0x101A0FC74, 0x102384260, 0x10221CFD0, 0x102375C30
# 取值函数的三个调用点：(bl 地址, 客户端所在寄存器偏移, 是否注销)。J81 没有能力位 2，取到空指针不能调用
CALLS = ((0x100C8FAAC, 0x1E0, False), (0x100C9815C, 0x1E0, True), (0x101375098, 8, False))
_FMOV_D0_M1, _RET, _MOV_W1_0, _MOV_X29_SP, _STP_FRAME, _LDP_FRAME = (
    0x1E7E1000, 0xD65F03C0, 0x52800001, 0x910003FD, 0xA9BF7BFD, 0xA8C17BFD)


def _words(*w):
    return b"".join(x.to_bytes(4, "little") for x in w)


def _ldr_x(rt, rn, offset):
    return 0xF9400000 | offset // 8 << 10 | rn << 5 | rt


def _adrp_ldr(pc, rt, va):
    return isa.adrp(pc, va, rt), _ldr_x(rt, rt, va & 0xFFF)


def _instance(pc):
    return isa.adrp(pc, INSTANCE, 8), _ldr_x(0, 8, INSTANCE & 0xFFF)


def _cbz_x0(pc, target):
    return 0xB4000000 | ((target - pc) // 4 & 0x7FFFF) << 5


def _getter():
    """原函数先查 once 再跳去 dispatch_once；改成直接 dispatch_once，并顺带置 w1=0，腾出调用点一格做 cbz。"""
    f = GESTURE
    old = (_STP_FRAME, _MOV_X29_SP, *_adrp_ldr(f + 8, 8, ONCE_PREDICATE), 0xB100051F, 0x540000A1,
           *_instance(f + 24), _LDP_FRAME, _RET)
    new = (_STP_FRAME, _MOV_X29_SP,
           isa.adrp(f + 8, ONCE_PREDICATE, 0), isa.add_lo12(ONCE_PREDICATE, 0, 0),
           isa.adrp(f + 16, ONCE_BLOCK, 1), isa.add_lo12(ONCE_BLOCK, 1, 1), isa.bl(f + 24, ONCE),
           *_instance(f + 28), _MOV_W1_0, _LDP_FRAME, _RET)
    old += (isa.adrp(f + 40, ONCE_PREDICATE, 0), isa.add_lo12(ONCE_PREDICATE, 0, 0))
    return f, _words(*old), _words(*new)


def _call(at, offset, unregister):
    load, call = _ldr_x(2, 19, offset), at + 4
    if unregister:
        old = (isa.bl(at, GESTURE), load, _MOV_W1_0, isa.bl(at + 12, UNREGISTER))
        new = (isa.bl(at, GESTURE), _cbz_x0(call, at + 16), load, isa.bl(at + 12, UNREGISTER))
    else:
        old = (isa.bl(at, GESTURE), load, _FMOV_D0_M1, _MOV_W1_0, isa.bl(at + 16, REGISTER))
        new = (isa.bl(at, GESTURE), _cbz_x0(call, at + 20), load, _FMOV_D0_M1, isa.bl(at + 16, REGISTER))
    return at, _words(*old), _words(*new)


def edits():
    """locationd 的改动，[(文件偏移, 原字节, 新字节)]。"""
    at = FACTORY
    old = bytes.fromhex("1f0440f2a0080054d4b100b0884241f91f0500b181090054")   # tst x0,#3; b.eq; …; dispatch_once 打日志
    new = (0x36000000 | ((FACTORY_DONE - at) // 4 & 0x3FFF) << 5,          # tbz w0, #0, done
           *_adrp_ldr(at + 4, 16, FACTORY_SLOT), 0x52800000, 0xD63F0200,   # mov w0, #0; blr x16
           isa.b(at + 20, FACTORY_STORE))
    out = [(at, old, _words(*new)), _getter(), *(_call(*c) for c in CALLS)]
    return [(va - BASE, a, b) for va, a, b in out]


class Motion(motion.Motion):
    id = "rootfs.motion"
    note = "locationd 补回 CLOscar"

    def locationd(self, ctx, original):
        return motion.patch_locationd(original, edits(), BSS_HEADER, FACTORY_SLOT)

    def cache_edits(self, ctx, cache):
        return ()
