"""放宽 iBEC 的 setpicture 文件大小上限：1 MiB → 8 MiB。

超过就报 "picture too large"。全屏 argb 的 Refract 开机图压缩后 1.5～4.6 MB（1536×2048 连纯色都要 1.49 MB），过不去。
后面的解码缓冲约 64 MiB，另有自己的边界检查，不用改。
定位：引用 "picture too large" 的 adr 之前 16 字节内的 `cmp xN, #0x100, lsl #12`，必须恰好一处。
"""
import struct

from core.patch import Patch
from patches.lib.epitaxy import isa

LIMIT_PAGES = 0x800                    # × 4 KiB


def _site(data):
    text = data.find(b"picture too large")
    hits = []
    for at in range(0, len(data) - 3, 4) if text > 0 else ():
        word = struct.unpack_from("<I", data, at)[0]
        if word & 0x9F000000 == 0x10000000 and isa.adr_target(word, at) == text:
            hits += [o for o in range(at - 16, at, 4)
                     if struct.unpack_from("<I", data, o)[0] & 0xFFFFFC1F == 0xF144001F]
    if len(hits) != 1:
        raise ValueError(f"iBEC 的开机图大小检查应恰好一处，找到 {len(hits)} 处")
    return hits[0]


class LogoSize(Patch):
    id = "ibec.logo_size"
    layer = "ibec"
    feature = "core"
    note = "开机图上限放宽到 8 MiB（全屏 Refract 图）"

    def apply(self, ctx, art):
        data = bytearray(open(art, "rb").read())
        offset = _site(data)
        word = struct.unpack_from("<I", data, offset)[0]
        struct.pack_into("<I", data, offset, word & ~(0xFFF << 10) | LIMIT_PAGES << 10)
        out = ctx.wk("iBEC.logo-size.raw")
        with open(out, "wb") as f:
            f.write(data)
        return out
