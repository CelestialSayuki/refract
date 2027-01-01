"""16 的精简清单，见 device/t7001/kc/strip.py。"""
from patches.device.t7001.kc import strip
from patches.lib.kernel import strip as engine

engine.IGNORED_SITES |= {0xfffffff006a21ae4}       # 核对过，TriStar 取自己的数据，adrp 的寄存器后来换了值


class Strip(strip.Strip):
    id = "kc.strip"
