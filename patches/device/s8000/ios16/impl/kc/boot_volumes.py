"""复用 APFS 2142 显式选卷，严格限定 J71sAP 20H392。"""

from core import log
from patches.device.t7000.ios16.impl.kc import boot_volumes
from patches.device.s8000.impl.dt.boot_volumes import bind_fstab, expected_paths
from patches.device.s8000.impl.dt.dt_patch import parse


def apply(ctx, art, patch_id):
    try:
        paths = expected_paths(ctx.t)
        dt = ctx.driver_work / "volumes.dt"
        ctx.tools.img4_extract(ctx.wk("boot_DT.img4"), dt)
        bind_fstab(parse(dt.read_bytes())["device-tree"], paths, verify=True)
        data, report = boot_volumes.apply(art, build="20H392")
        out = ctx.driver_work / "volumes.raw"
        out.write_bytes(data)
        boot_volumes.verify_after(art, out.read_bytes(), report, build="20H392")
    except (KeyError, ValueError) as exc:
        log.die(f"N66AP 内核选卷失败：{exc}")
    ctx.patch_reports[patch_id] = {key: report[key] for key in (
        "profile", "apfs_version", "input_sha256", "output_sha256", "verification")}
    return out
