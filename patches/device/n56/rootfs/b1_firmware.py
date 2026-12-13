import os

from core.overlay import SourceItem, SourceOverlay
from patches.device.n56.ios16.impl.rootfs.common import device_model

# iPhone 6 Plus(N56) 板上 B1 固件是 barbera.*，iPhone 6(N61) 是 tempranillo.*。
# 校验用的文件名按机型取，目录布局（C-4345__s-B1）两边相同。
B1_FILES_BY_MODEL = {
    "N56": (
        "barbera.trx", "barbera.clmb", "barbera.txcb",
        "P-barbera_M-CORO_V-m__m-3.7.txt", "P-barbera_M-CORO_V-m__m-5.1.txt",
        "P-barbera_M-CORO_V-t__m-3.7.txt", "P-barbera_M-CORO_V-u__m-3.7.txt",
    ),
    "N61": (
        "tempranillo.trx", "tempranillo.clmb", "tempranillo.txcb",
        "P-tempranillo_M-CORO_V-m__m-3.7.txt", "P-tempranillo_M-CORO_V-m__m-5.1.txt",
        "P-tempranillo_M-CORO_V-t__m-3.7.txt", "P-tempranillo_M-CORO_V-u__m-3.7.txt",
    ),
}


def b1_files(ctx):
    return B1_FILES_BY_MODEL.get(device_model(ctx), B1_FILES_BY_MODEL["N56"])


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
