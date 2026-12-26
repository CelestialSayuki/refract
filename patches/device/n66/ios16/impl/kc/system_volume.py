"""从 N56 的离线 KPF 结果中仅取 J71sAP 20H392 的 rootvp 适配。"""
from pathlib import Path
from subprocess import CalledProcessError
from types import SimpleNamespace

from core import log
from patches.device.s8000.ios16.impl.kc.drivers import HASHES
from patches.device.t7000.ios16.impl.kc import palera1n


def adapt(current, reference, report):
    evidence = report["rootvp_authentication_evidence"]
    if (report["status"] != "offline-validated" or report["stock_sha256"] != HASHES["j71s"]
            or report["stock_ssv_required"] is not True or len(evidence) != 1):
        raise ValueError("需要 J71sAP 20H392 唯一且已验证的 rootvp 记录")
    entry = evidence[0]
    start = int(entry["offset"], 16)
    if start % 4 or not 0 <= start <= len(current) - 4 or len(current) != len(reference):
        raise ValueError("rootvp 记录与当前内核布局不符")
    span = slice(start, start + 4)
    before = int(entry["stock_instruction"], 16).to_bytes(4, "little")
    after = int(entry["patched_instruction"], 16).to_bytes(4, "little")
    if current[span] != before or reference[span] != after or before == after:
        raise ValueError("rootvp 与现有补丁冲突或 KPF 输出不符")
    data = bytearray(current)
    data[span] = reference[span]
    return data


def apply(ctx, art, patch_id):
    work = ctx.driver_work
    stock = work / "j71s.raw"
    # 在独立上下文中运行，避免把整套 kc.palera1n 注册到 N66 的启动清单。
    probe = SimpleNamespace(t={"version": "ios16", "jailbreak_mode": "rootless"}, patch_reports={})
    try:
        reference = palera1n._apply(probe, stock, stock, work / "system-volume")
        report = probe.patch_reports["kc.palera1n"]
        data = adapt(Path(art).read_bytes(), Path(reference).read_bytes(), report)
    except (KeyError, ValueError, CalledProcessError) as exc:
        log.die(f"N66 System 卷适配失败：{exc}，详见 {work / 'system-volume'}")
    out = work / "system-volume.raw"
    out.write_bytes(data)
    ctx.patch_reports[patch_id] = {
        "stock_sha256": report["stock_sha256"],
        "rootvp_authentication_bypassed": True,
        "rootvp_authentication_evidence": report["rootvp_authentication_evidence"],
    }
    log.warn("N66 移植内核已跳过根卷封印认证，仅应配合可信的本地系统映像使用。")
    return out
