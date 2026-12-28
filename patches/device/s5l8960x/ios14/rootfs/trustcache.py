"""J72 iOS 14 的 TrustCache：J96 14.8 原版清单 + 实际换进系统卷的每个程序（cdhash 都从要部署的文件现算）。"""
import os
from pathlib import Path

from core import log
from core.trustcache import TrustCache
from patches.device.s5l8960x.ios13.rootfs.mrm import WIFI_LOADER
from patches.device.s5l8960x.rootfs import venc
from patches.device.s5l8960x.ios13.rootfs import agx
from patches.device.s5l8960x.ios14.rootfs import launchd_cache as launchd
from patches.device.s5l8960x.ios14.rootfs.bluetooth import build_bluetoothd
from patches.device.s5l8960x.rootfs.system_fixes import build_backupd, build_installd
from patches.device.s5l8960x.ios14.rootfs.agx import IOS14
from patches.device.s5l8960x.ios14.rootfs.motion import build_locationd
from patches.system.ios14.rootfs import checkra1n
from patches.lib.jailbreak.cydia import machos as cydia_machos
from patches.lib.keys.bagkey import build_keybagd
from patches.shared.rootfs import mount_volumes


def deployed(ctx):
    features = ctx.t.get("features", ())
    paths = [build_locationd(ctx), build_keybagd(ctx), *mount_volumes.machos(ctx), *agx.machos(ctx, IOS14), *venc.machos(ctx),
             build_backupd(ctx), build_installd(ctx)]
    if "bluetooth" in features:
        if not ctx.donor_dir:
            log.die("蓝牙程序取自 donor 快照，还没有快照：先跑 volumes（会自动抓）")
        paths += [build_bluetoothd(ctx), os.path.join(ctx.donor_dir, "usr/sbin/BlueTool")]
    if "wifi" in features:
        paths.append(os.path.join(ctx.mount_rootfs(ctx.native), WIFI_LOADER))
    if "checkra1n" in features:
        paths += [*checkra1n.prepare(ctx)["machos"], *cydia_machos(ctx)]
    return paths


def build(ctx):
    stock, output = ctx.wk("trustcache.stock.raw"), ctx.wk("trustcache.full.raw")
    ctx.tools.img4_extract(ctx.donor("trustcache"), stock)
    typed = dict(TrustCache._cdhash_any(path) for path in deployed(ctx))
    cache = launchd.build(ctx)
    typed[TrustCache._cdhash(cache["plist"], cache["sig"])] = TrustCache.HASH_SHA256
    typed.update((bytes.fromhex(entry["cdhash"]), entry["hash_type"]) for entry in agx.cache_plan(ctx, IOS14)["trustcache_entries"])
    Path(output).write_bytes(TrustCache.merge(Path(stock).read_bytes(), typed))
    return output
