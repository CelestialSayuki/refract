import os

from core import log
from core.native_device import native_device
from core.overlay import SourceItem, SourceOverlay

B1_FILES = (
    "barbera.trx",
    "barbera.clmb",
    "barbera.txcb",
    "P-barbera_M-CORO_V-m__m-3.7.txt",
    "P-barbera_M-CORO_V-m__m-5.1.txt",
    "P-barbera_M-CORO_V-t__m-3.7.txt",
    "P-barbera_M-CORO_V-u__m-3.7.txt",
)
N61_FILES = tuple(name.replace("barbera", "tempranillo") for name in B1_FILES)


class B1Firmware(SourceOverlay):
    id = "rootfs.b1_firmware"
    feature = "wifi"
    scope = "device"
    note = "从本机 SystemA 复制完整 B1 Wi-Fi/蓝牙固件目录"
    items = (
        SourceItem(
            source="device_s1:usr/share/firmware/wifi/C-4345__s-B1",
            dest="usr/share/firmware/wifi/C-4345__s-B1",
            op="copy",
            depends_on_signing=True,
        ),
    )

    def apply(self, ctx, art=None):
        ctx.verify_device_system(ctx.ssh)
        device = native_device(ctx)
        required = N61_FILES if device.model == "N61" else B1_FILES
        if ctx.donor_dir:
            # 快照模式：B1 固件从本地快照复制，这里只检查快照中的文件非空。
            base = os.path.join(ctx.donor_dir, "usr/share/firmware/wifi/C-4345__s-B1")
            for name in required:
                path = os.path.join(base, name)
                if not os.path.isfile(path) or os.path.getsize(path) == 0:
                    log.die(f"donor 快照中的 B1 固件缺失或为空: {path}")
        else:
            base = "/mnt1/usr/share/firmware/wifi/C-4345__s-B1"
            ctx.ssh.sh(" && ".join(f'test -s "{base}/{name}"' for name in required))
        log.log(f"  B1 固件：{device.model} ({device.firmware})")
        super().apply(ctx, art)
