"""17.7.12（tvOS 17.6.1 内核）的 AppleUSBHSICPort，改法和原因见 device/s5l8960x/kc/hsic_ready.py。"""
from patches.device.s5l8960x.kc import hsic_ready


class HsicReady(hsic_ready.KcHsicReady):
    id = "kc.hsic_ready"
    fields = (0x798, 0x428)
