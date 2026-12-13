"""N61（iPhone 6）的 BCM4345 Wi-Fi：芯片管理器改法与 N56 完全一致，只换固件三件套。

iPhone 6 与 6 Plus 同为 C-4345__s-B1，但板上固件是 tempranillo.*（N56 是 barbera.*）。
tvOS 16.6 的 AppleBCMWLAN 工厂同样删掉了 4345 分支，配置表 0x218 字节在 15 与 16 之间逐字节相同，
所以这里只把 MODEL 切到 N61：原生固件改读 ios15-19H422/n61/firmware（tempranillo），
hashstore 的基线摘要用 N61_APPROVED / N61_LENGTHS（TRX 与 N56 同值，clmb 5519 字节）。
"""
from patches.device.n56.ios16.impl.kc import wlan_4345 as base



def build(*args, **kwargs):
    # MODEL 是 N56 模块的模块级变量：只在本次构建期间切到 N61，之后还原，免得同一进程里后续的 N56 构建串到 N61 的固件
    base.MODEL = "N61"
    try:
        return base.build(*args, **kwargs)
    finally:
        base.MODEL = "N56"
