"""13.7 的 TrustCache：系统镜像原版清单 + 实际要部署的每个程序，cdhash 都现算。"""
import os
from pathlib import Path

from core.trustcache import TrustCache
from patches.shared.rootfs import checkra1n, mount_volumes
from patches.device.t7000.rootfs import launchd_cache
from patches.system.ios13.rootfs.bluetoothd import build_bluetoothd
from patches.device.t7000.rootfs.thermal.build import prepare as prepare_thermal
from patches.system.ios13.rootfs.backupd_empty_snapshot import build_backupd
from patches.device.t7000.ios13.rootfs.baseband import cache_plan
from patches.system.ios13.rootfs.installd_empty_containers import build_installd
from patches.device.t7000.rootfs import a8_parts
from patches.lib.jailbreak.cydia import machos as cydia_machos
from patches.lib.keys.bagkey import build_keybagd
from patches.lib.userland.dsc_derive.macho import is_macho


def build(ctx):
    from core.patch import select
    chosen = {patch.id for patch in select(ctx.t)["rootfs"]}
    apfs14 = Path(ctx.donor("apfs14"))                                  # rootfs.finish 换进去的 iOS 14 fsck
    paths = [os.fspath(p) for p in sorted(apfs14.rglob("*")) if p.is_file() and not p.is_symlink() and is_macho(p)]
    paths += [build_installd(ctx), build_backupd(ctx), build_keybagd(ctx), *mount_volumes.machos(ctx), *a8_parts.machos(ctx)]
    if "rootfs.thermal_platform" in chosen:
        paths.append(prepare_thermal(ctx)["daemon"])
    if "rootfs.bluetooth_userland" in chosen:
        paths += [build_bluetoothd(ctx), os.path.join(ctx.mount_rootfs(ctx.native), "usr/sbin/BlueTool")]
    if "rootfs.checkra1n_bootstrap" in chosen:
        paths += [*checkra1n.for_target(ctx)["machos"], *cydia_machos(ctx)]
    typed = dict(TrustCache._cdhash_any(path) for path in paths)
    cache = launchd_cache.build(ctx)
    typed[TrustCache._cdhash(cache["plist"], cache["sig"])] = TrustCache.HASH_SHA256
    if "rootfs.baseband_compatibility" in chosen:
        typed.update((bytes.fromhex(entry["cdhash"]), entry["hash_type"])
                     for entry in cache_plan(ctx)["trustcache_entries"])
    stock, output = ctx.wk("trustcache.stock.raw"), ctx.wk("trustcache.full.raw")
    ctx.tools.img4_extract(ctx.donor("trustcache"), stock)
    Path(output).write_bytes(TrustCache.merge(Path(stock).read_bytes(), typed))
    return output
