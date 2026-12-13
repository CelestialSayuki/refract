"""N56 iOS 15 companion：N66 19H422 缓存里的库逐个派生成独立 dylib（可续跑），派生本身见 patches.lib.dsc_derive。"""
import hashlib
import json
import os
from pathlib import Path
import shutil

from patches.lib.dsc_derive import derive as dsc
from patches.lib.dsc_derive.cache import CACHE, CacheIndex
from patches.lib.dsc_derive.derive import VERSION, Resolver, _prefetch, build_one, extract, extractor, upgrade_method_selrefs
from patches.lib.dsc_derive.toolchain import setup
from .dependencies import closure


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + '.part')
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2, default=str) + '\n')
    temp.replace(path)


def source_roots(ctx):
    # Normal Context lookup reuses its readonly source mounts (including the
    # already mounted first-batch images). No source paths are hard-coded here.
    roots = {kind: Path(ctx.mount_rootfs(kind)) for kind in ('j96', 'n66')}
    import plistlib
    for kind, root in roots.items():
        version = plistlib.loads((root / 'System/Library/CoreServices/SystemVersion.plist').read_bytes())
        if version.get('ProductBuildVersion') != '19H422':
            raise ValueError(f'{kind}: companion requires same-version 19H422 sources')
    return roots


def directory(ctx):
    return Path(ctx.wk('companion'))


def derive(ctx, roots=None, extra_libraries=(), require_complete=True):
    setup()
    roots = roots or source_roots(ctx)
    work = directory(ctx)
    work.mkdir(parents=True, exist_ok=True)
    report_path = work / 'libraries-report.json'
    entries = json.loads(report_path.read_text()) if report_path.exists() else {}
    fingerprint = {kind: _cache_identity(root / CACHE) for kind, root in roots.items()}
    if not (work / 'sources.json').exists() or json.loads((work / 'sources.json').read_text()) != fingerprint:
        entries = {}
        shutil.rmtree(work / 'extracted', ignore_errors=True)
    write_json(work / 'sources.json', fingerprint)
    with CacheIndex(roots['n66'] / CACHE) as source, CacheIndex(roots['j96'] / CACHE) as target:
        from .dependencies import LIBRARIES
        plan = closure(source, target, roots['j96'], roots=LIBRARIES + tuple(extra_libraries))
        plan['candidates'] = list(LIBRARIES)
        plan['extra_roots'] = list(extra_libraries)
        plan['added_dependencies'] = sorted(set(plan['libraries']) - set(LIBRARIES))
        write_json(work / 'dependencies.json', plan)
        if plan['problems']:
            raise ValueError(f"strong dependencies unavailable: {plan['problems']}")
        tool, output, resolver = extractor(work), work / 'libraries', Resolver(source)
        failures = {}
        failed_path = work / 'failures.json'
        prior_failures = json.loads(failed_path.read_text()) if failed_path.exists() else {}
        from patches.lib.dsc_derive.selector_registration import helper_identity
        backend = helper_identity()
        repair_key = hashlib.sha256(b''.join(Path(dsc.__file__).with_name(name).read_bytes()
            for name in ('cache.py', 'derive.py', 'normalize.py', 'selectors.py', 'selector_registration.py')) +
            json.dumps(fingerprint, sort_keys=True).encode() + json.dumps(backend, sort_keys=True).encode()).hexdigest()
        order = dependency_order(plan)
        for library in order:
            entry = entries.get(library)
            path = output / library.lstrip('/')
            if (entry and 'method_selrefs' not in entry and entry.get('version') == VERSION
                    and path.exists() and hashlib.sha256(path.read_bytes()).hexdigest() == entry.get('sha256')):
                print(f'companion15 method names -> __objc_selrefs {library}', flush=True)
                upgrade_method_selrefs(library, output, entry)
                write_json(report_path, entries)

        def reusable(library):
            path = output / library.lstrip('/')
            entry = entries.get(library, {})
            if (entry.get('version') == VERSION and path.exists()
                    and hashlib.sha256(path.read_bytes()).hexdigest() == entry.get('sha256')
                    and ('selector_registration' not in entry or entry['selector_registration']['backend'] == backend)):
                return 'built'
            prior = prior_failures.get(library, {})
            extracted_path = work / 'extracted' / library.lstrip('/')
            if (prior.get('repair_key') == repair_key and extracted_path.is_file()
                    and hashlib.sha256(extracted_path.read_bytes()).hexdigest() == prior.get('extracted_sha256')):
                return 'failed'
            return None

        _prefetch(roots['n66'] / CACHE, tool, [lib for lib in order if reusable(lib) is None], work / 'extracted')
        todo = []
        for index, library in enumerate(order, 1):
            state = reusable(library)
            if state == 'failed':
                failures[library] = prior_failures[library]
            elif state is None:
                todo.append((index, library))

        def one(item):
            index, library = item
            print(f'companion15 derive {index}/{len(order)} {library}', flush=True)
            extracted_path = work / 'extracted' / library.lstrip('/')
            try:
                extracted = extract(roots['n66'] / CACHE, tool, library, work / 'extracted')
                return library, build_one(library, extracted, output, work, source, target, resolver), None
            except Exception as error:
                return library, None, dict(type=type(error).__name__, error=str(error), repair_key=repair_key,
                    extracted_sha256=hashlib.sha256(extracted_path.read_bytes()).hexdigest() if extracted_path.exists() else None)

        # Libraries are independent; fork workers inherit the open cache indexes.
        global _job
        _job = one
        import multiprocessing
        with multiprocessing.get_context('fork').Pool(os.cpu_count() or 1) as pool:
            results = pool.map(_run_job, todo, chunksize=1)
        for library, entry, failure in results:
            if failure is None:
                entries[library] = entry
            else:
                failures[library] = failure
                entries.pop(library, None)
                (output / library.lstrip('/')).unlink(missing_ok=True)
                print(f"companion15 pending {library}: {failure['error']}", flush=True)
        write_json(report_path, entries)
        write_json(work / 'failures.json', failures)
        write_json(work / 'progress.json', progress(plan, entries, failures, output))
        if failures and require_complete:
            raise ValueError(f'{len(failures)} companion libraries still pending; successful real images retained in {report_path}')
    return output, entries, plan


_job = None


def _run_job(item):
    return _job(item)


def _cache_identity(path):
    with __import__('core.dyld_cache', fromlist=['DyldCache']).DyldCache(path) as cache:
        return [{'name': p.name, 'uuid': f.uuid.hex(), 'size': len(f.data)}
                for p, f in cache._files.items()]


def dependency_order(plan):
    result, seen = [], set()
    def visit(path):
        if path in seen:
            return
        seen.add(path)
        for load in plan['images'][path]['dependencies']:
            if load['owner'] == 'derive-n66':
                visit(load['path'])
        result.append(path)
    for path in plan['libraries']:
        visit(path)
    return result


def progress(plan, entries, failures, output):
    complete = set(entries) & set(plan['libraries'])
    closed = set(complete)
    while True:
        bad = {path for path in closed if any(load['owner'] == 'derive-n66' and
               not load['weak'] and load['path'] not in closed for load in plan['images'][path]['dependencies'])}
        if not bad:
            break
        closed -= bad
    return dict(planned=len(plan['libraries']), completed=len(complete),
                dependency_closed=sorted(closed), pending=sorted(set(plan['libraries']) - complete),
                failures=failures, signing_inputs=dict(paths=[str(output / p.lstrip('/')) for p in sorted(closed)],
                                                     detached=[], cache_plans=[]))
