"""N56 Mav10 基带固件（16H88 bbfw + 本机个性化 bbticket/sbl1），并复制到个性化 Preboot。"""
from core.patch import Patch
from patches.device.t7000.ios16.impl.rootfs import baseband
from patches.device.t7000.ios16.rootfs._common import system


class BasebandFirmware(Patch):
    id = "rootfs.baseband_firmware"
    layer = "rootfs"
    # finish 会把 usr/standalone 复制进 Preboot；放在它之后，Preboot 里多余的 Mav10 副本只删一次。
    role = "finalize"
    feature = "baseband"
    requires = ("rootfs.base_stream",)
    after = ("rootfs.finish",)
    note = "N56 16H88 Mav10 + 本机基带票据"

    def apply(self, ctx, art=None):
        baseband.apply(ctx, ctx.ssh, system(ctx))
