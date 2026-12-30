"""16 的共享缓存里没有 N66 的基带机型了，两处补上：

- TelephonyUtil 按机型查 product / radio / vendor，查不到就全清零：CommCenter 报 unrecognized machine/model，locationd 建 QMI 客户端时崩溃，
  升级后的数据迁移一直等它，停在进度条末尾。没有基带也要改。在查表失败的分支里加一段：机型键是 ("N", 66) 时给 product 0x23（15.8.8 的值），
  接着走同用 Mav13 的 J128 那条（radio 2、vendor 1），别的照旧清零。
- libCommCenterBase 的硬件配置表：0x23 那项指到 iPhone 8 Plus 的配置 6；它会置 Mav16 才认的 Attach APN 标志，只清这一位。
"""
import struct

from core.patch import Patch

MODEL = (0x1937c714c, bytes.fromhex("210100543f150071202400545f150071e02300545f01096ba02300548a23003469230034"
                                    "494027b03f310db9494027b03f350db9494027b03f390db91f810db9"),
         struct.pack("<16I",
                     0x540000e1, 0x7100153f, 0x7a451944, 0x7a491144,        # 末项的比较合并成 b.ne、cmp、ccmp、ccmp
                     0x540023e0, 0x340023ca, 0x340023a9,                    # b.eq / cbz / cbz 命中
                     0xd280084c, 0xf2c009cc, 0xeb0c017f,                    # x12 = 'N' << 32 | 66 ; cmp x11, x12
                     0x52800469, 0x54000160,                                # mov w9, #0x23 ; b.eq J128 那条
                     0xb90d311f, 0xb90d351f, 0xb90d391f, 0xb90d811f))       # 四个字段清零
RADIO = ((0x1f03bd4e6, bytes.fromhex("9d"), bytes.fromhex("b6")),
         (0x1f0364bb8, bytes.fromhex("69ea0739"), bytes.fromhex("7fea0739")))


class BasebandProduct(Patch):
    id = "rootfs.baseband_product"
    layer = "rootfs"
    role = "overlay"
    note = "CommCenter 认 N66 和它的 Mav13 基带"

    def cache_edits(self, ctx, cache):
        return (MODEL, *(RADIO if "baseband" in ctx.t["features"] else ()))

    def apply(self, ctx, art=None):
        """改动由 rootfs.dyld_cache 统一写。"""
