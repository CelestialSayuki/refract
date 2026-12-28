"""iPhone 6（N61）能装的系统。键是 systems/ 下的系统名。

还没给 N61 做的：13、14 的 Touch ID 和音频驱动（见 device/t7000/kc/native.py）；
16 的相机能力位沿用 N56，iPhone 6 没有光学防抖，要按 N61 原生表核。
"""
from ports.t7000 import ports

PORTS = ports("n71")
for system in ("ios13", "ios14"):
    PORTS[system]["exclude"] = ["kc.touchid"]
