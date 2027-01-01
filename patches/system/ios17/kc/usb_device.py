"""按不支持 USB 受限模式（TRM）处理，原因见 system/ios16/kc/usb_device.py。"""
from patches.lib.kernel.step import KernelStep

EDITS = (
    (0xfffffff005e6ff18, 0x37680100, 0xd503201f),   # tbnz w0, #13 → nop（管理器按不支持 TRM）
    (0xfffffff005e9b088, 0x52800014, 0x52800034),   # mov w20, #0 → #1（端口 TRM 默认关闭）
)


class UsbDevice(KernelStep):
    id = "kc.usb_device"
    note = "按不支持 USB 受限模式（TRM）处理"

    def edit(self, ctx, ed):
        for site in EDITS:
            ed.write(*site)
