"""14.8 的 TrustCache：系统镜像原版清单 + 实际要部署的每个程序。"""
from pathlib import Path

from core.trustcache import TrustCache
from patches.shared.rootfs import checkra1n, mount_volumes
from patches.device.t7000.rootfs import launchd_cache
from patches.device.t7000.rootfs.thermal.build import prepare as prepare_thermal
from patches.device.t7000.ios14.rootfs import baseband_product, motion_platform
from patches.device.t7000.ios14.rootfs.bluetoothd import BLUETOOL_CDHASH, build_bluetoothd
from patches.device.t7000.rootfs import a8_parts
from patches.lib.jailbreak.cydia import machos as cydia_machos
from patches.lib.keys.bagkey import build_keybagd
from patches.lib.userland.dyld_cache import plan_userland


def build(ctx):
    from core.patch import select
    chosen = {patch.id for patch in select(ctx.t)["rootfs"]}
    # all 流程里前面的阶段收尾会卸载源镜像，缓存下来的路径都在挂载点下：先挂回去
    ctx.mount_userland()
    ctx.mount_rootfs("j96")
    paths = [build_keybagd(ctx), *mount_volumes.machos(ctx), *a8_parts.machos(ctx)]
    typed, edits = {}, []
    if "rootfs.thermal_platform" in chosen:
        paths += prepare_thermal(ctx).values()
    if "rootfs.motion_platform" in chosen:
        paths.append(motion_platform.build_locationd(ctx))
        edits += motion_platform.CACHE_EDITS
    if "rootfs.baseband_product" in chosen:
        edits += baseband_product.CACHE_EDITS
    if "rootfs.bluetoothd" in chosen:
        paths.append(build_bluetoothd(ctx))
        typed[BLUETOOL_CDHASH] = TrustCache.HASH_SHA256
    if "rootfs.checkra1n_bootstrap" in chosen:
        paths += [*checkra1n.for_target(ctx)["machos"], *cydia_machos(ctx)]
    typed.update(TrustCache._cdhash_any(path) for path in paths)
    cache = launchd_cache.build(ctx)
    typed[TrustCache._cdhash(cache["plist"], cache["sig"])] = TrustCache.HASH_SHA256
    # 各功能改共享缓存里不同的页，放全部改动一起生效后的 cdhash
    if edits:
        typed.update((bytes.fromhex(entry["cdhash"]), entry["hash_type"])
                     for entry in plan_userland(ctx, edits, owner="ios14-cache")["trustcache_entries"])
    stock, output = ctx.wk("trustcache.stock.raw"), ctx.wk("trustcache.full.raw")
    ctx.tools.img4_extract(ctx.donor("trustcache"), stock)
    Path(output).write_bytes(TrustCache.merge(Path(stock).read_bytes(), typed))
    return output
