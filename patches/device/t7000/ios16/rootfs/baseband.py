"""N56 Mav10 基带固件放进 System16（与 15 的 rootfs.baseband_firmware 相同来源与路径）。

iOS 16 仍按 /usr/local/standalone/firmware/Baseband/Mav10（libTelephonyUtil/libBasebandCapabilities）和
/usr/standalone/firmware/Baseband/（libBBUpdater）找固件，8 Plus 的 rootfs 里没有 Mav10。
bbfw 取自 N56 16H88 IPSW（n56ap 身份），bbticket.der / sbl1.mbn 必须用本机 SystemA 上个性化过的；
再按 15 的做法复制到个性化 Preboot 根下。
"""
import tempfile
from pathlib import Path

from core.patch import Patch
from patches.device.t7000.impl.rootfs.baseband_firmware import (
    DEVICE_FIRMWARE, FIRMWARE_PATHS, PERSONALIZED, build_firmware_root,
)
from patches.system.ios16.impl.rootfs.common import personalized_preboot, put, source, system, system_a


def apply(ctx, rd, mnt):
    """mnt：System16 挂载点。个性化的 bbticket / sbl1 取自本机 SystemA（或 donor 快照）。"""
    # bbfw 按本机机型身份取（N56 → n56ap / N61 → n61ap）
    root = build_firmware_root(Path(ctx.ipsw_input(ctx.native)), source(ctx).out / "baseband",
                               board=ctx.t["device"]["model"])
    personal = {name: system_a(ctx, f"{DEVICE_FIRMWARE}/{name}") for name in PERSONALIZED}
    with tempfile.TemporaryDirectory() as tmp:
        for name, data in personal.items():
            (Path(tmp) / name).write_bytes(data)
        for relative in FIRMWARE_PATHS:
            rd.sh(f'rm -rf "{mnt}/{relative}" && mkdir -p "{mnt}/{relative}"')
            rd.deploy_path(str(root / relative), f"{mnt}/{relative}", uid=0, gid=0)
            for name in PERSONALIZED:
                put(rd, Path(tmp) / name, f"{mnt}/{relative}/{name}", 0o644)
    prefix = f"{mnt}/{personalized_preboot(ctx)}"
    rd.sh(f'mkdir -p "{prefix}/{DEVICE_FIRMWARE}" && cp -a "{mnt}/{DEVICE_FIRMWARE}/." "{prefix}/{DEVICE_FIRMWARE}/"')
    rd.sh(f'rm -rf "{prefix}/usr/standalone/firmware/Baseband/Mav10"')
    for relative in FIRMWARE_PATHS:
        rd.sh(f'/usr/sbin/chown -R 0:0 "{mnt}/{relative}"')
    rd.sh(f'/usr/sbin/chown -R 0:0 "{prefix}/usr/local" && sync')
    return rd.sh(f'ls -l "{mnt}/{DEVICE_FIRMWARE}" "{prefix}/{DEVICE_FIRMWARE}"').decode()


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
        apply(ctx, ctx.ssh, system(ctx))
