"""17 的 AMFI policy syscall 入口长什么样，做法见 jailbreak/palera1n/kc/paleinfo_runtime.py。"""
from patches.jailbreak.palera1n.kc import paleinfo_runtime


class PaleinfoRuntime(paleinfo_runtime.PaleinfoRuntime):
    id = "kc.paleinfo_runtime"
    entry = (0xd10343ff, 0x38, (0x7101783f, None, 0x71017c3f))      # cmp w1, #0x5e; b.le; cmp w1, #0x5f
