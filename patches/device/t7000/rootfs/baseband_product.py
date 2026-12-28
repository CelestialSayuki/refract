"""CommCenter 认 A8 iPhone：libCommCenterBase 的 GsmRadioPersonality::getHardwareConfiguration 按产品号查硬件配置，
13 起从 0x1b 开始，N56（0x11）、N61 落空就没有基带（NoBBRadioModule，基带停在 05c6:9008）。Telephony 里机型仍认得
（radio 2、vendor 1），Mav10 的选择和 FairPlay 的 product-id 都靠它，不改。各系统怎么改见 <系统>/rootfs/baseband_product.py。
"""
from core.overlay import SourceOverlay


class BasebandProduct(SourceOverlay):
    feature = "baseband"
    note = "CommCenter 认本机的产品号"
    edits = ()                  # 各系统填，共享缓存的 (地址, 原字节, 新字节)

    def cache_edits(self, ctx, cache):
        return [(address, bytes.fromhex(before), bytes.fromhex(after)) for address, before, after in self.edits]
