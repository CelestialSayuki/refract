"""系留 bootx 启动也用原生的 TZ0 大小（12MB），让睡眠唤醒时 SEP 能从内存恢复。

iBEC 0x870012b00(arg) 设 TZ0（carveout region 4，基址 0x800000000）：arg==0 → 0xC00000，否则 0x1E00000；
后面的 region 0x18 及主内存都接在 TZ0 之后自动排。原生从 NAND 启动走 fsboot（0x8700009dc 传 0）= 12MB；
bootx 本是刷机/恢复用的（恢复 SEP 要更大的 TZ0），两处都传 2 = 30MB。

唤醒不经过 iBoot：LLB（iBSS 同代码 0x18038ec08）固定把 TZ0 设回 12MB。开机时 sepOS 在 30MB 的 TZ0 里
运行并存下睡眠状态，唤醒后 TZ0 变成 12MB，SEP ROM 接受 Tz0 和 ART 后恢复校验失败（SEP ROM boot panic）。
把 bootx 的两处传参改成 0，与 fsboot 的内存布局一致；SEP 自己登记的需求 com.apple.System.tz0-size 也是 0xC00000。
"""
import struct

from core.patch import Patch

BASE = 0x870000000
TZ0_SETUP = 0x870012B00
SITES = (0x870000D2C, 0x870000F88)      # bootx 里 mov w0, #2 ; bl 0x870012b00
MOV_W0_2, MOV_W0_0 = 0x52800040, 0x52800000


def _bl(pc, target):
    return 0x94000000 | (((target - pc) >> 2) & 0x3FFFFFF)


class Tz0Native(Patch):
    id = "ibec.tz0_native"
    layer = "ibec"
    feature = "macos"
    note = "bootx 用原生 12MB TZ0，与唤醒时 LLB 恢复的一致"

    def apply(self, ctx, art):
        data = bytearray(open(art, "rb").read())
        for site in SITES:
            off = site - BASE
            word, call = struct.unpack_from("<II", data, off)
            if word != MOV_W0_2 or call != _bl(site + 4, TZ0_SETUP):
                raise ValueError(f"iBEC bootx 的 TZ0 传参处不符 {site:#x}")
            struct.pack_into("<I", data, off, MOV_W0_0)
        out = ctx.wk("iBEC.tz0.raw")
        with open(out, "wb") as f:
            f.write(data)
        return out
