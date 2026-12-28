"""14.8 的 J96 内核里 kerninfo 用的地址，做法见 jailbreak/checkra1n/kc/checkra1n.py。"""
from patches.jailbreak.checkra1n.kc import checkra1n
from patches.jailbreak.checkra1n.kc.checkra1n import Layout
from patches.lib.epitaxy import isa


class Checkra1n(checkra1n.Checkra1n):
    id = "kc.checkra1n"
    layout = Layout(0xfffffff0070ab030, (0x3f0, 0x3f8), data=0xfffffff007764040, code=0xfffffff0070f8ac4,
           hook=0xfffffff0074fe784,
           remount=((0xfffffff00686f1c8, 0xeb08001f, 0xeb00001f),      # cmp x0, x8 (kernel_task) → cmp x0, x0
                    (0xfffffff00686f210, 0x37701280, isa.NOP)))
