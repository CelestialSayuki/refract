"""iPad Air 蜂窝版（J72）能装的系统。键是 systems/ 下的系统名。"""
from ports.s5l8960x import ports

PORTS = ports(baseband=True, tested=("ios13", "ios14", "ios15", "ios16"))
del PORTS["ios13"]["default_placement"]             # 覆盖原机系统安装已上机

# 仅离线准备机型数据。按蜂窝版选表，不取基带固件和票据。
PREPARE = {
    "ios17": {"model": "J72b", "product": "iPad7,6"},
    "ios18": {"model": "J172", "product": "iPad7,12"},
}
