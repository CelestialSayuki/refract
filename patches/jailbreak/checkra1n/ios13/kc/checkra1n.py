"""13.7 的 J96 内核里 kerninfo 用的地址，做法见 jailbreak/checkra1n/kc/checkra1n.py。"""
from patches.jailbreak.checkra1n.kc import checkra1n
from patches.jailbreak.checkra1n.kc.checkra1n import Layout


class Checkra1n(checkra1n.Checkra1n):
    id = "kc.checkra1n"
    layout = Layout(0xfffffff007091ab8, (0x3c8, 0x3d0), data=0xfffffff0076ea700, code=0xfffffff0076aa828,
           hook=0xfffffff007490e78, kernel_slide=0xfffffff007096268)
