"""J72 iOS 13 的 TrustCache：J96 13.7 原版清单 + 实际换进系统卷的每个程序。

cdhash 都从要部署的文件现算，不写死；补丁没选中的不加。共享缓存的改动都由 rootfs.agx 一次写入，用改后的 cdhash；mrm.plist 改过时按重签后的分离签名加。
"""
import os

from core import log
from core.tools import run
from core.trustcache import TrustCache

MACHO = (b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe")


def _machos(root):
    for current, _, files in os.walk(root):
        for name in files:
            path = os.path.join(current, name)
            if os.path.islink(path):
                continue
            with open(path, "rb") as stream:
                if stream.read(4) in MACHO:
                    yield path


def deployed(ctx):
    """换进系统卷的程序：rootfs.finish 的 iOS 14 fsck / apfs.fs，与各覆盖层生成或搬来的守护进程。"""
    from patches.system.ios13.rootfs.backupd_empty_snapshot import build_backupd
    from patches.system.ios13.impl.rootfs.bluetoothd import build_bluetoothd
    from patches.system.ios13.rootfs.installd_empty_containers import build_installd

    from patches.device.s5l8960x.ios13.rootfs.agx import machos as agx_machos
    from patches.lib.keys.bagkey import build_keybagd
    from patches.shared.impl.rootfs import mount_volumes
    from patches.device.s5l8960x.ios13.rootfs.motion_replies import build_locationd
    from patches.device.s5l8960x.ios13.rootfs.venc import machos as venc_machos

    apfs14 = ctx.donor("apfs14")
    paths = [os.path.join(apfs14, "sbin/fsck"),
             *_machos(os.path.join(apfs14, "System/Library/Filesystems/apfs.fs")),
             build_installd(ctx), build_backupd(ctx), build_locationd(ctx), build_keybagd(ctx), *mount_volumes.machos(ctx),
             *agx_machos(ctx), *venc_machos(ctx)]
    if "bluetooth" in ctx.t.get("features", ()):
        if not ctx.donor_dir:
            log.die("蓝牙程序取自 donor 快照，还没有快照：先跑 volumes（会自动抓）")
        paths += [build_bluetoothd(ctx), os.path.join(ctx.donor_dir, "usr/sbin/BlueTool")]
    if "wifi" in ctx.t.get("features", ()):
        from patches.device.s5l8960x.ios13.impl.rootfs.mrm import WIFI_LOADER
        paths.append(os.path.join(ctx.mount_rootfs(ctx.native), WIFI_LOADER))
    if "checkra1n" in ctx.t.get("features", ()):
        from patches.system.ios13.impl.rootfs.checkra1n import prepare
        paths += prepare(ctx)["machos"]
    return paths


def build(ctx):
    cache = TrustCache(ctx)
    stock = ctx.wk("trustcache.stock.raw")
    run([ctx.tool("img4"), "-i", ctx.donor("trustcache"), "-o", stock])
    typed = {}
    for path in deployed(ctx):
        digest, kind = cache._cdhash_any(path)
        typed[digest] = kind
    from patches.device.s5l8960x.ios13.impl.rootfs.mrm import build_mrm
    mrm = build_mrm(ctx)
    typed[cache._cdhash(mrm["plist"], mrm["sig"])] = 2
    from patches.device.s5l8960x.ios13.rootfs.agx import cache_plan
    for entry in cache_plan(ctx)["trustcache_entries"]:
        typed[bytes.fromhex(entry["cdhash"])] = entry["hash_type"]
    raw = ctx.wk("trustcache.full.raw")
    with open(stock, "rb") as stream:
        original = stream.read()
    merged = cache.merge(original, typed)
    with open(raw, "wb") as stream:
        stream.write(merged)
    log.log(f"TrustCache: {(len(original) - 24) // 22} → {(len(merged) - 24) // 22} 条")
    return raw
