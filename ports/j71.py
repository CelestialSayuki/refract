"""iPad Air Wi-Fi 版（J71）能装的系统。键是 systems/ 下的系统名。与蜂窝版（J72）同一份内核，驱动都一样，只是没有基带。"""
from ports.s5l8960x import ports

PORTS = ports(baseband=False, tested=("ios13", "ios14", "ios15", "ios16"))       # 13～15 有用户上机反馈（#164），16 同 J72

# 仅离线准备机型数据。J71b 是第六代 iPad，不是 J71。
PREPARE = {
    "ios17": {"model": "J71b", "product": "iPad7,5"},
    "ios18": {"model": "J171", "product": "iPad7,11"},
}
