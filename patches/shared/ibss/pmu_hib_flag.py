"""iBSS 走 DFU 时也清 PMU 残留的休眠标志，和 LLB 冷启动一样做完整的 PMU 初始化。

iBootStage1（LLB 与 iBSS 是同一份代码）开机时判断"这次是不是从休眠唤醒"：
PMU NVRAM key0 满足 (key0 & mask) == 0x80 即带休眠标志（J81 15.8.8 mask 0xd8，N56 12.5.8 mask 0xd0）。
- 从 NAND 启动（LLB）：按 PMU 开机原因判断（cmp w0, #2），不是真唤醒就把标志清掉。
- 从 DFU 启动（iBSS）：一律当作唤醒（mov wR, #1），标志不清。

当作唤醒时平台初始化会跳过部分 PMU 寄存器表和充电器、电量计、限流的初始化（iBSS 串口里没有
"power supply type"），iBEC 不补。标志一旦残留（btn_rst 清不掉），每次走 DFU 都在这种状态下开机：
iBEC 不亮屏、内核 GPU 启动时整机挂住、内存类随机 panic。写回原版 LLB 冷启动一次才恢复。

把 DFU 分支的 "mov wR, #1" 改成 0，iBSS 就和 LLB 一样按开机原因判断。按指令序列定位，不写死偏移：
    tbz w0, #0, +0xc ; mov wR, #1（或 orr wR, wzr, #1） ; b +0x10 ; bl <开机原因> ; cmp w0, #2 ; cset wR, eq
其后 16 条内要有 cmp wX, #0x80（标志判断），必须恰好一处。J81 在 0x14584，N56 在 0x15410。
原机 iOS 12 的启动（core/boot12.py）也走 DFU，同样套用。
"""
import struct

from core.patch import Patch

MOV_ONE = (0x52800020, 0x320003E0)   # mov wR, #1 / orr wR, wzr, #1


def _site(data):
    words = struct.unpack_from(f"<{len(data) // 4}I", data)
    hits = []
    for i in range(len(words) - 22):
        if words[i] != 0x36000060 or (words[i + 1] & 0xFFFFFFE0) not in MOV_ONE:
            continue
        reg = words[i + 1] & 0x1F
        if (words[i + 2] != 0x14000004 or words[i + 3] >> 26 != 0x25 or words[i + 4] != 0x7100081F
                or words[i + 5] != 0x1A9F17E0 | reg):
            continue
        if any((w & 0xFFFFFC1F) == 0x7102001F for w in words[i + 6:i + 22]):
            hits.append((i + 1) * 4)
    if len(hits) != 1:
        raise ValueError(f"iBSS 休眠标志 DFU 分支应恰好一处，找到 {len(hits)} 处")
    return hits[0]


class PmuHibFlag(Patch):
    id = "ibss.pmu_hib_flag"
    layer = "ibss"
    feature = "core"
    note = "DFU 启动也清 PMU 休眠标志，补齐被跳过的 PMU/充电初始化"

    def apply(self, ctx, art):
        data = bytearray(open(art, "rb").read())
        offset = _site(data)
        reg = struct.unpack_from("<I", data, offset)[0] & 0x1F
        struct.pack_into("<I", data, offset, 0x52800000 | reg)   # mov wR, #0
        out = ctx.wk("iBSS.hib-flag.raw")
        with open(out, "wb") as f:
            f.write(data)
        return out
