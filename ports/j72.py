"""iPad Air 蜂窝版（J72）能装的系统。键是 systems/ 下的系统名。"""
from ports.s5l8960x import ports

PORTS = ports(baseband=True, tested=("ios13", "ios14", "ios15", "ios16", "ios17"))
del PORTS["ios13"]["default_placement"]             # 覆盖原机系统安装已上机
