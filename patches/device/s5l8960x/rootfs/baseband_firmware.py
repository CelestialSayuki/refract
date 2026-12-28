"""Mav7Mav8 基带固件与本机票据，14/15 共用。

系统卷里的两处与 13 相同；14 起 ABM 从 Preboot 的个性化目录读固件，做法同 N56 的 14/15：
要排在 finish 之后，因为 finish 会把 usr/standalone/firmware 整个复制进 Preboot，那份基带固件没人读，删掉省约 50 MB。
共享缓存的改动见 rootfs/baseband.py。运营商配置镜像里自带 iPad 版。
"""
import hashlib
from pathlib import Path

from core.overlay import SourceItem, SourceOverlay

SOURCE = "usr/local/standalone/firmware/Baseband/Mav7Mav8"


class BasebandFirmware(SourceOverlay):
    id = "rootfs.baseband_firmware"
    versions = ("ios14", "ios15")
    role = "finalize"
    feature = "baseband"
    after = ("rootfs.finish",)
    note = "本机 Mav7Mav8 基带固件与票据"
    items = tuple(SourceItem(source="device_s1:" + SOURCE, dest=dest, op="copy", depends_on_signing=True)
                  for dest in (SOURCE, "usr/standalone/firmware/Baseband/Mav7Mav8"))

    def apply(self, ctx, art=None):
        super().apply(ctx, art)
        manifest = hashlib.sha1(Path(ctx.im4m()).read_bytes()).hexdigest().upper()
        preboot = f"{self.mount}/private/preboot/{manifest}"
        source = f"{self.mount}/{SOURCE}"
        ctx.ssh.sh(f'test -s "{source}/bbticket.der" && test -s "{source}/sbl1.mbn"')
        ctx.ssh.sh(f'rm -rf "{preboot}/usr/standalone/firmware/Baseband"')
        ctx.ssh.sh(f'mkdir -p "{preboot}/{SOURCE}" && cp -a "{source}/." "{preboot}/{SOURCE}/" && '
                   f'/usr/sbin/chown -R 0:0 "{preboot}/usr/local"')
        ctx.ssh.sync()
