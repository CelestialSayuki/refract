"""Mav7 装完固件重启期间不提前拉高 HOST_READY（见 ios14/kc/hsic_ready.py），偏移换成 15 的。"""
from patches.device.s5l8960x.ios14.kc.hsic_ready import KcHsicReady as Base


class KcHsicReady(Base):
    slot = 0x788
    device_ready = 0x420
