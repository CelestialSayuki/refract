"""关 USB 限制模式（macOS 没有 ACM 来解除），主机经 usbmux 连得上。"""
from patches.lib.kernel.step import KernelStep
from patches.system.macos12.kc import _sites

OLD, NEW = 0x2A0103E2, 0x52800002          # mov w2, w1 → mov w2, #0


class UsbUnrestricted(KernelStep):
    id = "kc.usb_unrestricted"
    feature = "macos"
    note = "关 USB 限制模式（macOS 没有 ACM 来解除），主机经 usbmux 连得上"

    def edit(self, ctx, ed):
        site = _sites.load(ctx, "USB_UNRESTRICTED")
        ed.write(site, OLD, NEW)
