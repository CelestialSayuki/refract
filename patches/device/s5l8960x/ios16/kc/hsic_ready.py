"""16.7（tvOS 16.6 内核）的 AppleUSBHSICPort，改法和原因见 device/s5l8960x/kc/hsic_ready.py。"""
from patches.device.s5l8960x.kc import hsic_ready


class HsicReady(hsic_ready.KcHsicReady):
    id = "kc.hsic_ready"
    fields = (0x7a0, 0x418)
