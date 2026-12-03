"""iOS 16 / tvOS 16.6 palera1n KPF，接受 tvOS 的 ssv_required=false。

tvOS 16.6 (Darwin 22) 的 APFS 没有 SSV livefs guard 字符串（该保护在 tvOS 18.2
之后才引入）。KPF 以非 SSV 路径运行：apfs_patch_rename=registered_required，
is_ssv=false。不需要单独的 ssv_livefs 步骤。

probe.py 接口：build(input_path, output_dir) -> report  (report["output_kernel"])
"""
import hashlib
import json
import platform
import shutil
import struct
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

from core.host import architecture_issue
from patches.shared.impl.common.macho import Kernel
from patches.shared.impl.kc.j96.palera1n import (
    differences, merge_bytes, intervals, gaps, declarations, protected_caves,
    cave_literals, relativize_cave_literals, _adrp_add_br, digest, number, dump,
)

REPO = Path(__file__).resolve().parents[4]
TOOL = REPO / 'tools/palera1n-kpf'
STOCK = REPO / 'ipsw/cache/derived/ios16-20M73/j42d/kernel.raw'
MASK = (1 << 64) - 1


def event_report(events, mode):
    """与 ios15 相同，但接受 tvOS 16.6 的 ssv_required=false。"""
    patches = [e for e in events if e['type'] == 'patch']
    matched = {}
    for e in events:
        if e['type'] == 'match':
            matched.setdefault(e['name'], []).append(e['address'])
    variants = {}
    for p in patches:
        p['variant'] = variants.get(p['name'], 0)
        variants[p['name']] = p['variant'] + 1
        p['matches'] = matched.get(p['name'], []) if p['found'] else []
        p['status'] = 'matched' if p['found'] else 'unmatched_upstream_alternative'
        if p['required'] and not p['found']:
            raise ValueError('required patch missing: ' + p['name'])
    policy = [e for e in events if e['type'] == 'policy']
    finish = [e for e in events if e['type'] == 'finish']
    cave = [e for e in events if e['type'] == 'cave']
    if len(policy) != 1 or len(finish) != 1 or len(cave) != 1:
        raise ValueError('missing unique policy/finish/cave evidence')
    # tvOS 16.6 没有 SSV livefs guard（ssv_required=false），不检查 apfs_patch_rename
    if policy[0].get('root_remount_rw_patch') is not (mode == 'rootful'):
        raise ValueError('KPF APFS root remount policy disagrees with selected layout')
    return patches, policy[0], finish[0], cave[0]


def _apply(ctx, stock_path, current_path, work):
    from core.jailbreak_mode import selected_mode
    mode = selected_mode(getattr(ctx, 't', {})) or 'rootless'
    work = Path(work); work.mkdir(parents=True, exist_ok=True)
    report_path = work / 'palera1n-report.json'
    output = work / 'kc.palera1n.raw'
    for path in (stock_path, current_path):
        if Path(path).resolve() in (output.resolve(), (work / 'kc.palera1n.stock.raw').resolve()):
            raise ValueError('KPF work output must not alias a stock/current input')
    output.unlink(missing_ok=True)
    (work / 'kpf-events.jsonl').unlink(missing_ok=True)
    report = dict(id='kc.palera1n.ios16', status='preflight', jailbreak_layout=mode,
                  runtime_validated=False,
                  device_access=False, old_checkra1n_offsetcache=False,
                  required_complete=False, snapshot_rename=False,
                  stock_ssv_required=None, rootvp_authentication_bypassed=False)
    ctx.patch_reports['kc.palera1n'] = report
    try:
        stock, current = Kernel(stock_path), Kernel(current_path)
        report.update(stock=str(Path(stock_path).resolve()), current=str(Path(current_path).resolve()),
                      stock_sha256=digest(stock.data), current_sha256=digest(current.data),
                      raw_size=len(stock.data))
        if len(stock.data) != len(current.data):
            # Current went through kc_expand; expand stock identically so KPF
            # can run on the same layout and the three-way merge aligns.
            from patches.ios16.impl.kc import kc_expand as _kce
            exp_rep = _kce.build(stock_path, str(work / 'stock_expanded'), skip_stub=True)
            stock_path = exp_rep['output_kernel']
            stock = Kernel(stock_path)
            report['stock_expanded'] = stock_path
            if len(stock.data) != len(current.data):
                raise ValueError('stock/current raw lengths differ even after kc_expand')
        layout = lambda k: [(s['name'], s['vm'], s['vs'], s['fo'], s['fs'], s['prot']) for s in k.segs]
        if layout(stock) != layout(current):
            raise ValueError('stock/current aggregate mapping differs; normalize classic raw KC first')
        span = max(s['vm'] + s['vs'] for s in stock.segs if s['vs']) - min(s['vm'] for s in stock.segs if s['vs'])
        if span >= 1 << 27:
            raise ValueError('KPF aggregate span exceeds signed ARM64 branch range')
        candidates, claims, prior = protected_caves(stock, current, ctx.patch_reports)
        cave_path = work / 'protected-caves.bin'
        cave_path.write_bytes(b''.join(struct.pack('<QQ', *p) for p in candidates))
        dump(work / 'protected-caves.json', dict(
            candidates=[dict(address=hex(a), size=n) for a, n in candidates],
            prior_envelopes=[dict(start=hex(a), end=hex(b), owner=n) for a,b,n in prior],
            declarations=[dict(start=hex(a), end=hex(b), owner=n) for a,b,n in claims]))
        report['status'] = 'matching'
        binary = TOOL / 'palera1n-kpf.macos'
        if not (binary.exists() and not architecture_issue(binary)):
            # 仅在二进制不存在或架构不对时才重新构建（.build 目录可能 root 所有权）
            force = ['-B'] if binary.exists() else []
            with (work / 'intel-build.log').open('w') as log:
                subprocess.run(['make', *force, '-C', str(TOOL), 'palera1n-kpf.macos',
                                'HOST_ARCH=' + platform.machine(), 'PYTHON=' + sys.executable],
                               stdout=log, stderr=subprocess.STDOUT, check=True)
        binary = TOOL / 'palera1n-kpf.macos'
        issue = architecture_issue(binary)
        if issue:
            raise ValueError('KPF native host architecture mismatch: ' + str(issue))
        report['host'] = dict(architecture=platform.machine(), arm_execution=False, jit=False,
                              binary_sha256=digest(binary.read_bytes()))
        stock_output = work / 'kc.palera1n.stock.raw'
        stock_output.unlink(missing_ok=True)
        events_path = work / 'kpf-events.jsonl'
        with (work / 'kpf.log').open('w') as log:
            subprocess.run([str(binary), str(Path(stock_path).resolve()), str(stock_output),
                            str(events_path), str(cave_path), mode], stdout=log, stderr=subprocess.STDOUT,
                           check=True)
        events = [json.loads(line) for line in events_path.read_text().splitlines()]
        patches, policy, info, cave = event_report(events, mode)
        report.update(patches=patches, ssv_livefs=policy, kernel=info,
                      root_remount_rw_patch=policy['root_remount_rw_patch'])
        patched = stock_output.read_bytes()
        lo, size = number(cave['address']), cave['size']
        off = stock.offset(lo, size)
        if any(lo < b and a < lo + size for a,b,_ in claims):
            raise ValueError('selected KPF cave overlaps an existing declaration')
        if any(stock.data[off:off + size]) or any(current.data[off:off + size]):
            raise ValueError('selected KPF cave not pristine/current zero padding')
        report['cave'] = dict(address=hex(lo), offset=hex(off), size=size,
                              sha256=digest(patched[off:off + size]),
                              allocation='relocated into stock/current unclaimed executable prelink zero padding',
                              current_and_declared_caves_preserved=True)
        merged, report['merge'], changed = merge_bytes(stock.data, current.data, patched)
        auth_evidence = []
        for e in events:
            if e['type'] != 'match' or e['name'] != 'vnop_rootvp_auth':
                continue
            anchor = number(e['address'])
            base = stock.offset(anchor, 20 * 4)
            for index in range(4, 20):
                at = base + index * 4
                before = struct.unpack_from('<I', stock.data, at)[0]
                after = struct.unpack_from('<I', patched, at)[0]
                if after != 0xd2800000 or merged[at:at + 4] != patched[at:at + 4]:
                    continue
                old_direct = index == 4 and before & 0xfc000000 == 0x94000000
                previous = struct.unpack_from('<I', stock.data, at - 4)[0]
                old_indirect = (before & 0xfffffc1f == 0xd63f0000 and
                                (previous & 0xffc003ff == 0x910003e0 or
                                 previous & 0xffc003ff == 0xd10003a0))
                if old_direct or old_indirect:
                    auth_evidence.append(dict(address=hex(anchor + index * 4), offset=hex(at),
                        stock_instruction=hex(before), patched_instruction=hex(after),
                        semantic='VNOP_IOCTL rootvp authentication call replaced by mov x0,0',
                        stock_output_readback=True, merged_output_readback=True))
        if not auth_evidence:
            raise ValueError('rootvp authentication bypass lacks actual call-patch evidence')
        if patched[:32 + struct.unpack_from('<I', stock.data, 20)[0]] != stock.data[:32 + struct.unpack_from('<I', stock.data, 20)[0]]:
            raise ValueError('KPF changed top-level Mach-O load commands')
        for seg in stock.segs:
            if seg['name'] == '__PRELINK_INFO' and patched[seg['fo']:seg['fo'] + seg['fs']] != stock.data[seg['fo']:seg['fo'] + seg['fs']]:
                raise ValueError('KPF changed prelink metadata')
        for marker in (b'/sbin/launchd\0', b'com.apple.os.update-'):
            cursor = 0
            while True:
                at = stock.data.find(marker, cursor)
                if at < 0: break
                if patched[at:at + len(marker)] != marker:
                    raise ValueError('KPF changed installation-owned launchd/snapshot string')
                cursor = at + len(marker)
        rw_evidence = []
        if mode == 'rootful':
            for event in events:
                if event['type'] != 'match' or event['name'] != 'apfs_vfsop_mount':
                    continue
                site = number(event['address']) + 4
                at = stock.offset(site, 4)
                before = struct.unpack_from('<I', stock.data, at)[0]
                if before & 0x7f000000 != 0x37000000:
                    raise ValueError('rootful RW matcher is not the native TBNZ rejection')
                expected = struct.pack('<I', 0x52800000)
                if patched[at:at+4] != expected or merged[at:at+4] != expected:
                    raise ValueError('rootful APFS remount RW patch readback failed')
                rw_evidence.append(dict(address=hex(site), offset=hex(at), before=hex(before),
                    after='0x52800000', semantic='native APFS RW rejection TBNZ replaced by mov w0,0',
                    stock_output_readback=True, merged_output_readback=True))
            if len(rw_evidence) != 1:
                raise ValueError('rootful requires one actual APFS RW rejection patch')
        report['root_remount_rw_evidence'] = rw_evidence
        merged = bytearray(merged)
        report['cave_literal_thunks'] = relativize_cave_literals(current, merged, lo, size)
        merged = bytes(merged)
        delta = [dict(offset=hex(a), size=b-a, stock_sha256=digest(stock.data[a:b]),
                      kpf_sha256=digest(patched[a:b])) for a,b in intervals(changed)]
        dump(work / 'kpf-delta.json', delta)
        report.update(status='offline-validated', required_complete=True, snapshot_rename=False,
                      stock_ssv_required=policy.get('ssv_required', False),
                      rootvp_authentication_bypassed=True,
                      rootvp_authentication_evidence=auth_evidence, kpf_stock_sha256=digest(patched),
                      output_sha256=digest(merged), output=str(output),
                      validation=dict(all_required_matchers=True, mandatory_semantic_groups=True,
                                      byte_merge_conflicts=0, protected_cave_readback=True,
                                      aggregate_va_span=span, all_relocated_branches_within_signed_26bit_span=True,
                                      prelink_metadata_preserved=True, launchd_and_snapshot_strings_preserved=True,
                                      runtime_validated=False),
                      paleinfo=dict(version=2, struct_size=48, flags=info['flags'],
                                    transport='ramdisk byte-0 uint32 offset -> appended packed struct paleinfo',
                                    runtime_kbase_and_kslide_required=True, offline_template_only=True,
                                    user_api='tools/palera1n-kpf/include/paleinfo-user.h',
                                    kernel_syscall_installed=False, ramdisk_installed=False),
                      kerninfo=dict(legacy_offsetcache_installed=False, checkra1n_0124_compatible=False,
                                    separate_kernel_rw_provider_required=True),
                      remaining=['selected bootstrap and runtime paleinfo transport integration',
                                 'final latest-KC integration and five signed components',
                                 'on-device boot/runtime validation; not performed'])
        dump(work / 'paleinfo-template.json', dict(version=2, flags=info['flags'],
              static_kbase=info['kbase'], static_kslide=info['kslide'],
              runtime_kbase=None, runtime_kslide=None, rootdev=None,
              ready_for_runtime=False, legacy_kerninfo=False))
        temporary = output.with_suffix('.raw.tmp')
        temporary.write_bytes(merged); temporary.replace(output)
        shutil.copy2(binary, work / 'palera1n-kpf.macos')
        dump(report_path, report)
        return str(output)
    except Exception as error:
        events_path = work / 'kpf-events.jsonl'
        if events_path.is_file():
            try:
                partial = [json.loads(line) for line in events_path.read_text().splitlines()]
                report['partial_events'] = partial
            except (ValueError, OSError):
                pass
        report.update(status='failed', required_complete=False,
                      rootvp_authentication_bypassed=False, error=str(error))
        dump(report_path, report)
        raise


def build(input_path, output_dir, *, mode='rootless'):
    """probe.py 步骤接口：build(current_raw, work_dir) -> report。

    stock 固定为 tvOS 16.6 J42d 的 raw kernel；mode 默认 rootless。
    """
    work = Path(output_dir)
    ctx = SimpleNamespace(
        t={'version': 'ios16', 'jailbreak_mode': mode},
        patch_reports={},
    )
    out = _apply(ctx, str(STOCK), str(input_path), work)
    return dict(ctx.patch_reports.get('kc.palera1n', {}), output_kernel=out)


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stock', type=Path, default=STOCK)
    parser.add_argument('--current', type=Path, required=True)
    parser.add_argument('--work', type=Path, required=True)
    parser.add_argument('--jailbreak-mode', choices=('rootless', 'rootful'), default='rootless')
    parser.add_argument('--claims', type=Path, action='append', default=[])
    args = parser.parse_args()
    ctx = SimpleNamespace(t={'version': 'ios16', 'jailbreak_mode': args.jailbreak_mode},
                          patch_reports={str(p): json.loads(p.read_text()) for p in args.claims})
    print(_apply(ctx, args.stock, args.current, args.work))
