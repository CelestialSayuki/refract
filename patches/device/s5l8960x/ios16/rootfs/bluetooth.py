from patches.device.s5l8960x.rootfs.bluetooth import J97, NO_MULTI_ADVERTISING
from patches.system.ios16.rootfs import bluetooth

# BlueTool 先问 MobileGestalt 的 WifiVendor。15 找 AppleBCMWLANCore 节点，16 只找 AppleOLYHAL；J72 的旧驱动没有后者，每次等 5 秒，30 秒后 BlueTool 超时退出。
# 改回找 AppleBCMWLANCore：名字写在“没有节点”那句日志的位置（add x0, x0, #0x3dd → #0x431）
WIFI_VENDOR = ((0x19c4e9008, bytes.fromhex("00740f91"), bytes.fromhex("00c41091")),
               (0x19c52d431, b"failed to fetch w", b"AppleBCMWLANCore\0"))


class Bluetooth(bluetooth.Bluetooth):
    id = "rootfs.bluetooth"
    model, model_site = J97, (0x67b71c, 0x2fc87c)
    edits = ((0x50a238, *NO_MULTI_ADVERTISING),)

    def cache_edits(self, ctx, cache):
        return WIFI_VENDOR
