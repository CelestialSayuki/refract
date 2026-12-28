"""15.8.8 的 AMFI policy syscall 入口长什么样，做法见 jailbreak/palera1n/kc/paleinfo_runtime.py。"""
from patches.jailbreak.palera1n.kc import paleinfo_runtime


class PaleinfoRuntime(paleinfo_runtime.PaleinfoRuntime):
    id = "kc.paleinfo_runtime"
    entry = (0xd10403ff, 0x28, (0x51016828, 0x7100291f))      # sub w8, w1, #0x5a; cmp w8, #0xa
