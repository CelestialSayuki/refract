"""iPad mini 2 Wi-Fi 版（J85）能装的系统。键是 systems/ 下的系统名。

驱动代码仍从 J72 的 12.5.8 内核搬：两份内核的 178 个 kext 只差功放（MAX98711 / CS35L19）和触摸参数（C1F15 / C1F14），
功放 13.7 起的内核都自带，触摸参数从 J85 自己的内核取。
"""
from ports.s5l8960x import macos12, ports

PORTS = {
    **ports(baseband=False, tested=("ios13", "ios14", "ios15", "ios16")),       # 13、14 是用户上机反馈（#164），16 同 J72
    "macos12": macos12(),
}
del PORTS["ios17"]                                  # 功放驱动还差一处没对上，内核建不出来
