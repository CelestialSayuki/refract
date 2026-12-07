"""N56 Mav10 基带固件放进 System16（与 15 的 rootfs.baseband_firmware 相同来源与路径）。

iOS 16 仍按 /usr/local/standalone/firmware/Baseband/Mav10（libTelephonyUtil/libBasebandCapabilities）和
/usr/standalone/firmware/Baseband/（libBBUpdater）找固件，8 Plus 的 rootfs 里没有 Mav10。
bbfw 取自 N56 16H88 IPSW（n56ap 身份），bbticket.der / sbl1.mbn 必须用本机 SystemA 上个性化过的；
再按 15 的做法复制到个性化 Preboot 根下。
"""
import tempfile
from pathlib import Path

from core.native_device import native_device
from patches.n56.shared.impl.rootfs.baseband_firmware import (
    DEVICE_FIRMWARE, FIRMWARE_PATHS, PERSONALIZED, build_donor_firmware_root, build_firmware_root,
)
from patches.n56.ios16.impl.rootfs.common import OUT, REPO, personalized_preboot, put, system_a

IPSW = REPO / "ipsw/iPhone_5.5_12.5.8_16H88_Restore.ipsw"


def apply(ctx, rd, mnt):
    """mnt：System16 挂载点。优先从 16H88 IPSW 或本机 donor 快照/SystemA 取 Mav10 与个性化票据。"""
    model = native_device(ctx).model
    native_ipsw = REPO / "ipsw" / ctx.t["native"]["ipsw"]
    ipsw_path = native_ipsw if native_ipsw.is_file() else IPSW
    if ipsw_path.is_file():
        root = build_firmware_root(ipsw_path, OUT / f"baseband-{model.lower()}", model=model)
        personal = {name: system_a(ctx, f"{DEVICE_FIRMWARE}/{name}") for name in PERSONALIZED}
    elif ctx.donor_dir:
        root = build_donor_firmware_root(ctx.donor_dir, OUT / f"baseband-{model.lower()}")
        personal = {}
    else:
        ctx.ssh.mount(ctx.t["mounts"]["native"], "/mnt1", ro=True)
        for relative in FIRMWARE_PATHS:
            rd.sh(f'rm -rf "{mnt}/{relative}" && mkdir -p "{mnt}/{relative}" && '
                  f'cp -a "/mnt1/{DEVICE_FIRMWARE}/." "{mnt}/{relative}/"')
        root = personal = None

    if root is not None:
        with tempfile.TemporaryDirectory() as tmp:
            for name, data in personal.items():
                (Path(tmp) / name).write_bytes(data)
            for relative in FIRMWARE_PATHS:
                rd.sh(f'rm -rf "{mnt}/{relative}" && mkdir -p "{mnt}/{relative}"')
                rd.deploy_path(str(root / relative), f"{mnt}/{relative}", uid=0, gid=0)
                for name in PERSONALIZED:
                    if name in personal:
                        put(rd, Path(tmp) / name, f"{mnt}/{relative}/{name}", 0o644)
    prefix = f"{mnt}/{personalized_preboot(ctx)}"
    rd.sh(f'mkdir -p "{prefix}/{DEVICE_FIRMWARE}" && cp -a "{mnt}/{DEVICE_FIRMWARE}/." "{prefix}/{DEVICE_FIRMWARE}/"')
    rd.sh(f'rm -rf "{prefix}/usr/standalone/firmware/Baseband/Mav10"')
    for relative in FIRMWARE_PATHS:
        rd.sh(f'/usr/sbin/chown -R 0:0 "{mnt}/{relative}"')
    rd.sh(f'/usr/sbin/chown -R 0:0 "{prefix}/usr/local" && sync')
    return rd.sh(f'ls -l "{mnt}/{DEVICE_FIRMWARE}" "{prefix}/{DEVICE_FIRMWARE}"').decode()
