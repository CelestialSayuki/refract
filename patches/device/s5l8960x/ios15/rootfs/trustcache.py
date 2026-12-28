"""J72 iOS 15 的 TrustCache：J96 15.8.8 原版清单 + 实际换进系统卷的每个程序（cdhash 都从要部署的文件现算）。"""
import hashlib
import json
from pathlib import Path

from core import log
from core.trustcache import TrustCache
from patches.device.s5l8960x.rootfs import venc
from patches.device.s5l8960x.ios13.rootfs import agx
from patches.device.s5l8960x.rootfs.system_fixes import build_backupd, build_installd
from patches.device.s5l8960x.ios15.rootfs.bluetooth import build_bluetool, build_bluetoothd
from patches.device.s5l8960x.ios15.rootfs.agx import IOS15
from patches.device.s5l8960x.ios15.rootfs.motion import build_locationd
from patches.device.s5l8960x.ios15.rootfs.wifi_firmware import build_loader
from patches.system.ios15.rootfs.activation_legacy_sep import prepare as activation
from patches.lib.keys.bagkey import build_keybagd
from patches.shared.rootfs import mount_volumes


def deployed(ctx):
    features = ctx.t.get("features", ())
    mobileactivation = activation(ctx)
    paths = [build_locationd(ctx), build_keybagd(ctx), *mount_volumes.machos(ctx), mobileactivation["binary"], mobileactivation["library"],
             *agx.machos(ctx, IOS15), *venc.machos(ctx),
             build_backupd(ctx), build_installd(ctx)]
    if "bluetooth" in features:
        if not ctx.donor_dir:
            log.die("蓝牙程序取自 donor 快照，还没有快照：先跑 volumes（会自动抓）")
        paths += [build_bluetoothd(ctx), build_bluetool(ctx)]
    if "wifi" in features:
        paths.append(build_loader(ctx))
    return paths


def build(ctx):
    """越狱部署前会拿这份清单逐条核对（system/ios15 的 tc_registry），所以另存一份报告。"""
    from core.patch import select
    paths, detached = deployed(ctx), []
    for patch in select(ctx.t)["rootfs"]:
        if hasattr(patch, "signing_inputs"):
            inputs = patch.signing_inputs(ctx)
            paths += [str(path) for path in inputs["paths"]]
            detached += inputs["detached"]
    typed = dict(TrustCache._cdhash_any(path) for path in paths)
    typed.update((TrustCache._cdhash(str(path), str(sig)), TrustCache.HASH_SHA256) for path, sig in detached)
    typed.update((bytes.fromhex(entry["cdhash"]), entry["hash_type"]) for entry in agx.cache_plan(ctx, IOS15)["trustcache_entries"])
    stock, output = ctx.wk("trustcache.stock.raw"), ctx.wk("trustcache.full.raw")
    ctx.tools.img4_extract(ctx.donor("trustcache"), stock)
    raw = TrustCache.merge(Path(stock).read_bytes(), typed)
    Path(output).write_bytes(raw)
    report = dict(build=ctx.t["build"], output=output, output_sha256=hashlib.sha256(raw).hexdigest(),
                  signed_files=[dict(cdhash=digest.hex(), hash_type=kind) for digest, kind in typed.items()])
    ctx.patch_reports["rootfs.trustcache"] = report
    Path(ctx.wk("trustcache.full.json")).write_text(json.dumps(report, indent=1) + "\n")
    return output
