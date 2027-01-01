"""APFS 2236 / SKS 的媒体密钥走旧式记录：六处与 16 一一对应（system/ios16/kc/sks_data.py）。

卷 cookie 那处 17 把判断反过来了（条件成立才跳去发 SKS61），所以是把 b.ne 改成 nop。
"""
from patches.lib.epitaxy import isa
from patches.system.ios16.kc import sks_data
from patches.system.ios16.kc.sks_data import MOV_W0_1


class SksData(sks_data.SksData):
    id = "kc.sks_data"
    controls = (
        (0xfffffff006ae4010, "56250294", MOV_W0_1),                 # 新建媒体密钥记录：tag 1
        (0xfffffff006ae40f0, "1e250294", MOV_W0_1),                 # 分发走旧回调
        (0xfffffff006ae58a8, "301f0294", MOV_W0_1),                 # 包装记录：tag 2
        (0xfffffff006ae58bc, "f4000034", isa.b(0xfffffff006ae58bc, 0xfffffff006ae58d8)),
        (0xfffffff006b04220, "ff8302d1", 0x52800000),               # class M 迁移：直接返回 0
        (0xfffffff006b04224, "fc6f04a9", isa.RET),
        (0xfffffff0065f96a0, "01280054", isa.NOP),                  # 不取 volume cookie
        (0xfffffff00660a1a0, "28008052", 0x52800008),               # 加载临时解锁凭据：版本 1 → 0
    )
