"""BCM4345 B1 的 Wi-Fi / 蓝牙固件目录，取自本机。"""
import os

from core.overlay import SourceItem, SourceOverlay
from patches.lib.model import hw


def b1_files(ctx):
    """该机型板上的 B1 固件文件名（N56 是 barbera.*，N61 是 tempranillo.*；目录布局两边相同）。"""
    prefix = hw(ctx)["wifi_firmware"]
    return (*(f"{prefix}.{ext}" for ext in ("trx", "clmb", "txcb")),
            *(f"P-{prefix}_M-CORO_V-{variant}.txt" for variant in ("m__m-3.7", "m__m-5.1", "t__m-3.7", "u__m-3.7")))


class WifiFirmware(SourceOverlay):
    id = "rootfs.wifi_firmware"
    feature = "wifi"
    scope = "device"
    note = "本机的 B1 Wi-Fi / 蓝牙固件目录"
    items = (
        SourceItem(
            source="device_s1:usr/share/firmware/wifi/C-4345__s-B1",
            dest="usr/share/firmware/wifi/C-4345__s-B1",
            op="copy",
            depends_on_signing=False,
        ),
    )

    def items_for(self, ctx):
        prefix = hw(ctx)["wifi_firmware"]
        if ctx.t["version"] != "ios13" or prefix == "barbera":
            return self.items
        # iOS 13 内核按 barbera 名查固件；板上是别的名字（如 N61 的 tempranillo）时，字节不变另存一份 barbera 名
        base = "usr/share/firmware/wifi/C-4345__s-B1/"
        alias = tuple(
            SourceItem(source="device_s1:" + base + name, dest=base + name.replace(prefix, "barbera"),
                       op="copy", depends_on_signing=False)
            for name in b1_files(ctx))
        return self.items + alias

    def apply(self, ctx, art=None):
        ctx.verify_device_system(ctx.ssh)
        names = b1_files(ctx)
        if ctx.donor_dir:
            # 快照模式：B1 固件从本地快照复制，这里只检查快照中的文件非空。
            base = os.path.join(ctx.donor_dir, "usr/share/firmware/wifi/C-4345__s-B1")
            for name in names:
                if not os.path.getsize(os.path.join(base, name)) > 0:
                    raise SystemExit(f"donor 快照中的 B1 固件为空: {name}")
        else:
            base = "/mnt1/usr/share/firmware/wifi/C-4345__s-B1"
            ctx.ssh.sh(" && ".join(f'test -s "{base}/{name}"' for name in names))
        super().apply(ctx, art)
