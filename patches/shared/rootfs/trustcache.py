"""13～15 的 TrustCache：系统镜像原版清单，加上各步骤换进系统卷的每个程序（Patch.signing_inputs），cdhash 都从要部署的文件现算。"""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path

from core import log
from core.patch import select
from core.trustcache import TrustCache


def collect(ctx):
    """选中的步骤换进系统卷的全部程序：[{owner, cdhash, hash_type, path?}]。"""
    paths, detached, records = {}, {}, []
    for step in select(ctx.t)["rootfs"]:
        inputs = step.signing_inputs(ctx)
        paths.update((str(path), step.id) for path in inputs.get("paths", ()))
        detached.update((tuple(map(str, pair)), step.id) for pair in inputs.get("detached", ()))
        records += [dict(owner=step.id, cdhash=digest.hex(), hash_type=kind) for digest, kind in inputs.get("entries", ())]
    with ThreadPoolExecutor(8) as pool:
        for (path, owner), (digest, kind) in zip(paths.items(), pool.map(TrustCache._cdhash_any, paths)):
            records.append(dict(owner=owner, path=path, cdhash=digest.hex(), hash_type=kind))
    for (path, signature), owner in detached.items():
        records.append(dict(owner=owner, path=path, cdhash=TrustCache._cdhash(path, signature).hex(),
                            hash_type=TrustCache.HASH_SHA256))
    return records


def build(ctx):
    records = collect(ctx)
    stock, output = Path(ctx.wk("trustcache.stock.raw")), Path(ctx.wk("trustcache.full.raw"))
    ctx.tools.img4_extract(ctx.donor("trustcache"), str(stock))
    raw = TrustCache.merge(stock.read_bytes(), {bytes.fromhex(row["cdhash"]): row["hash_type"] for row in records})
    output.write_bytes(raw)
    report = dict(build=ctx.t["build"], output=str(output), output_sha256=hashlib.sha256(raw).hexdigest(), signed_files=records)
    ctx.patch_reports["rootfs.trustcache"] = report
    Path(ctx.wk("trustcache.full.json")).write_text(json.dumps(report, indent=1) + "\n")
    log.log(f"TrustCache: {(stock.stat().st_size - 24) // 22} → {(len(raw) - 24) // 22} 条")
    return str(output)
