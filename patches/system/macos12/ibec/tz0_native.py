"""系留 bootx 启动也用原生的 TZ0 大小（12MB），让睡眠唤醒时 SEP 能从内存恢复。

（地址是 iPad Air 2 的 iBEC，只作说明：补丁按指令特征找，见 sites。）
iBEC 0x870012b00(arg) 设 TZ0（carveout region 4，基址 0x800000000）：arg==0 → 0xC00000，否则 0x1E00000；
后面的 region 0x18 及主内存都接在 TZ0 之后自动排。原生从 NAND 启动走 fsboot（0x8700009dc 传 0）= 12MB；
bootx 本是刷机/恢复用的（恢复 SEP 要更大的 TZ0），两处都传 2 = 30MB。

唤醒不经过 iBoot：LLB（iBSS 同代码 0x18038ec08）固定把 TZ0 设回 12MB。开机时 sepOS 在 30MB 的 TZ0 里
运行并存下睡眠状态，唤醒后 TZ0 变成 12MB，SEP ROM 接受 Tz0 和 ART 后恢复校验失败（SEP ROM boot panic）。
把 bootx 的两处传参改成 0，与 fsboot 的内存布局一致；SEP 自己登记的需求 com.apple.System.tz0-size 也是 0xC00000。
"""
import struct

from core.patch import Patch
from patches.lib.epitaxy import isa

MOV_W0_2, MOV_W0_0 = 0x52800040, 0x52800000
SIZES = (0x52A03C08, 0x52A01809)        # TZ0 设置函数里相邻的 mov w8, #0x1e00000 ; mov w9, #0xc00000
WITHIN = 16                             # 这两条离函数入口不超过这么多条


def sites(data):
    """bootx 里两处 mov w0, #2 ; bl <TZ0 设置函数> 的文件偏移（指令序号 × 4）。"""
    words = struct.unpack_from(f"<{len(data) // 4}I", data)
    sizes = [i for i in range(len(words) - 1) if words[i:i + 2] == SIZES]
    if len(sizes) != 1:
        raise ValueError(f"iBEC 里 TZ0 的两个大小应恰好一处，找到 {len(sizes)} 处")
    calls = {4 * i: isa.branch_target(words[i + 1], 4 * (i + 1)) for i in range(len(words) - 1)
             if words[i] == MOV_W0_2 and words[i + 1] >> 26 == 0x25}
    found = {at: target for at, target in calls.items() if 0 <= sizes[0] - target // 4 <= WITHIN}
    if len(found) != 2 or len(set(found.values())) != 1:
        raise ValueError(f"iBEC bootx 的 TZ0 传参应恰好两处，找到 {[hex(at) for at in found]}")
    return sorted(found)


class Tz0Native(Patch):
    id = "ibec.tz0_native"
    layer = "ibec"
    feature = "macos"
    note = "bootx 用原生 12MB TZ0，与唤醒时 LLB 恢复的一致"

    def apply(self, ctx, art):
        data = bytearray(open(art, "rb").read())
        for at in sites(data):
            struct.pack_into("<I", data, at, MOV_W0_0)
        out = ctx.wk("iBEC.tz0.raw")
        with open(out, "wb") as f:
            f.write(data)
        return out
