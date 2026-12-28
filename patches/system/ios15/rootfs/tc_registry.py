"""iOS 15 越狱部署前的 TrustCache 登记核对（与设备无关）。

目标的 trustcache_builder 需产出报告：output、output_sha256、signed_files[{cdhash, hash_type}]，
放在 ctx.patch_reports['rootfs.trustcache'] 或 ctx.wk('trustcache.full.json')。
"""
import hashlib
import importlib
import json
import struct
from pathlib import Path

from core.trustcache import TrustCache


def _matching_report(ctx, required):
    """Receipts alone are insufficient: read the actual v1 TC and type bytes."""
    candidates = [ctx.patch_reports.get('rootfs.trustcache', {})]
    saved = Path(ctx.wk('trustcache.full.json'))
    if saved.is_file():
        try:
            candidates.append(json.loads(saved.read_text()))
        except (OSError, ValueError):
            pass
    for report in candidates:
        try:
            raw = Path(report['output']).read_bytes()
            version, count = struct.unpack_from('<I', raw)[0], struct.unpack_from('<I', raw, 20)[0]
            if version != 1 or len(raw) != 24 + count * 22:
                continue
            if report.get('output_sha256') != hashlib.sha256(raw).hexdigest():
                continue
            _, entries = TrustCache._entries(raw)
            recorded = {r['cdhash']: r['hash_type'] for r in report['signed_files']}
            if any(recorded.get(digest) != kind or bytes.fromhex(digest) not in entries or
                   entries[bytes.fromhex(digest)][20] != kind for digest, kind in required.items()):
                continue
            ctx.patch_reports['rootfs.trustcache'] = report
            return report
        except (KeyError, OSError, ValueError, TypeError, struct.error):
            continue
    return None


def require_registered(ctx, required):
    """Offline prerequisite for explicit deployment; never obtains SSH/devices."""
    if not ctx.t.get('full_trustcache') or not ctx.t.get('trustcache_builder'):
        raise ValueError('deployment requires a combined TrustCache builder')
    report = _matching_report(ctx, required)
    if report is None:
        importlib.import_module(ctx.t['trustcache_builder']).build(ctx)
        report = _matching_report(ctx, required)
    if report is None:
        raise ValueError('actual combined TC does not register all deployed signature/type entries')
    return report
