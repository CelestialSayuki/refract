"""把合成要用的派生数据备齐：缺哪份算哪份，前一份重算过，后面的跟着重算。构建时自动调用：缺了、或者推它的源码、它读的配置表改过就重算。

pairs.json      harvest + vharvest   两边都有的 kext 里收来的函数对应
match.json      epitaxy.match         全内核匹配补上的外部函数
datamap.json    datamap              数据对象对应
layouts.json    layouts              保留类的字段位移
receivers.json  infer                类型流推不出的指针的类型

强制重算：python3 -m patches.lib.epitaxy.classes.prepare --force
"""
import hashlib
import inspect
import json
import re
import sys
from functools import lru_cache
from pathlib import Path

from patches.lib.epitaxy.classes import harvest, port
from patches.lib.parallel import put, shared

PORT = port.current()


def _pairs():
    from patches.lib.epitaxy.classes import vharvest
    harvest.main([])
    vharvest.main([])


def _match(matched=None):
    from patches.lib.epitaxy.classes.images import K12, K13
    harvest.match(K12(), K13(), {int(a, 16) for a in json.loads(harvest.OUT.read_text())}, matched)


def _pairs_and_match():
    """两份互不依赖的部分同时算：子进程收函数对应，本进程做全内核匹配。"""
    from patches.lib.epitaxy.classes.images import K12, K13
    from patches.lib.parallel import Task
    task = Task()
    process = task.start(_pairs)
    matched = harvest.match_all(K12(), K13())
    task.result()
    process.join()
    _match(matched)


def _datamap():
    from patches.lib.epitaxy.classes import datamap
    datamap.main([])


def _layouts():
    from patches.lib.epitaxy.classes import layouts
    layouts.main()


# 移植配置里只有改写、审查才读的表：改它们不影响前四份（函数、数据、布局）
TYPING = {"SITE_SEEDS", "RECEIVER_SEEDS", "RET_SEEDS", "FIELD_PRIOR", "FIELD_SEEDS", "CALL_SEEDS", "LOAD_SEEDS", "EXT_RET", "SLOT_RET", "MANUAL"}
CHECKS = {"SETTLED", "SETTLED_FIELDS", "SETTLED_CALLS", "SETTLED_PLAIN", "ACCEPTED", "WORDS", "IDLE"}      # 只有账本、审查和最后改指令时读


LAYOUT = {"FACTS", "MOVED_FIELDS", "INNER_FIELDS", "KEPT_VSLOTS", "GONE_SLOTS", "DIRECT", "NEW_SLOTS", "INTERFACES", "CALL_AFTER", "UNBORN"}      # 字段和槽号：不影响函数配对

PACKAGE = "patches.lib.epitaxy.classes."
ROOT = Path(__file__).parents[4]
IMPORT = re.compile(r"^\s*from (patches[\w.]*) import (\([^)]*\)|.*)$", re.M)


@lru_cache(maxsize=None)
def _content(path):
    return hashlib.sha1(path.read_bytes()).hexdigest()


def _flat(x):
    """按取值写成文本，集合、字典的次序不影响结果；文件看内容，放在哪个工作副本里都一样。"""
    if isinstance(x, Path) and x.is_file():
        return _content(x)
    if isinstance(x, dict):
        return "{%s}" % ",".join(sorted(f"{_flat(k)}:{_flat(v)}" for k, v in x.items()))
    if isinstance(x, (set, frozenset)):
        return "<%s>" % ",".join(sorted(map(_flat, x)))
    if isinstance(x, (list, tuple)):
        return "(%s)" % ",".join(map(_flat, x))
    return repr(vars(x)) if type(x).__repr__ is object.__repr__ and hasattr(x, "__dict__") else repr(x)


@lru_cache(maxsize=None)
def _sources(*names, without=()):
    """从这几个模块出发，沿 import 找到的全部源码 {模块: 内容}：结果只可能受它们影响。without：引用了但和结果无关的模块。"""
    out, todo = {}, [PACKAGE + n for n in names]
    while todo:
        name = todo.pop()
        path = ROOT / (name.replace(".", "/") + ".py")
        if name in out or name.startswith(PACKAGE) and name[len(PACKAGE):] in without or not path.exists():
            continue
        out[name] = path.read_text()
        for package, what in IMPORT.findall(out[name]):
            todo += [package, *(f"{package}.{x.split()[0]}" for x in what.split("#")[0].strip("() \n").replace("\n", " ").split(",") if x.strip())]
    return dict(sorted(out.items()))


def _digest(names, skip, without=()):
    """(源码和原始输入的指纹, {这些源码会读的配置表: 取值})。"""
    sources = _sources(*names, without=(*without, "steps"))
    text = "\n".join(sources.values())
    words = set(re.findall(r"\bPORT\.([A-Z][A-Z0-9_]+)", text))
    facts = {k: v for k, v in vars(PORT).items() if k.isupper() and k in words and k not in skip}
    if "STEPS" in facts and PORT.STEPS:                                                    # 版本差异表怎么盖上去的
        from patches.lib.epitaxy.classes import steps
        text += inspect.getsource(steps.slot_map) + inspect.getsource(steps.overlay)
    facts.setdefault("MANUAL", {a: to for a, to in PORT.MANUAL.items() if isinstance(a, int)})
    return hashlib.sha1(text.encode() + (Path(__file__).parents[1] / "native.c").read_bytes()).hexdigest(), facts


def _stamp(digest):
    text, facts = digest
    return hashlib.sha1((text + "\n".join(f"{k}={_flat(v)}" for k, v in sorted(facts.items()))).encode()).hexdigest()


def _per_kext(digest):
    """{kext: 指纹}：类型种子里以旧内核地址为键的行，只算到地址所在的那个 kext 头上。"""
    from patches.lib.epitaxy.classes.family_spec import members
    from patches.lib.epitaxy.classes.images import K12
    text, facts = digest
    spans = {b: [(a, a + len(raw)) for a, raw in K12().code(b)] for b in members()}
    own, common = {b: {} for b in spans}, dict(facts)
    for name in facts.keys() & {"SITE_SEEDS", "RECEIVER_SEEDS", "RET_SEEDS", "CALL_SEEDS", "LOAD_SEEDS", "MANUAL"}:
        common[name] = {}
        for key, value in facts[name].items():
            home = key if key in spans else None
            if isinstance(key, int) and name != "MANUAL":                                  # MANUAL 里的地址是大家共用的函数对应
                home = next((b for b, rows in spans.items() if any(lo <= key < hi for lo, hi in rows)), None)
            (common if home is None else own[home]).setdefault(name, {})[key] = value
    shared = _stamp((text, common))
    return {b: _stamp((shared, rows)) for b, rows in own.items()}


def ensure(force=False, defer=False):
    """defer：指针类型（receivers.json）过期时不在这里算，返回它的指纹，由调用者边搬边算，再用 finish 收尾。"""
    return shared(harvest.OUT.with_name(".prepare.lock"), lambda: not force and _fresh(), lambda: _ensure(force, defer))


def _digests():
    """(函数和数据对应的指纹, 布局的, 原生对照的)。"""
    match = _stamp(_digest(("harvest", "vharvest", "datamap"), TYPING | CHECKS | LAYOUT))
    layouts = _stamp(_digest(("layouts", "rewrite_classes"), TYPING | CHECKS, without=("rewrite", "infer", "rewrite_flow")))
    seen = None
    if PORT.NATIVE:
        from patches.lib.epitaxy.classes import witness
        seen = hashlib.sha1((match + _flat(Path(PORT.NATIVE))).encode() + Path(witness.__file__).read_bytes()).hexdigest()
    return match, layouts, seen


def _stale(path, digest):
    stamp = path.with_suffix(".stamp")
    return not path.exists() or not stamp.exists() or stamp.read_text() != digest


def _fresh():
    """全部现成。"""
    from patches.lib.epitaxy.classes import infer
    match, layouts, seen = _digests()
    want = {"pairs.json": match, "match.json": match, "layouts.json": layouts,
            **({} if PORT.SPLIT_OLD else {"datamap.json": match}), **({"native.json": seen} if PORT.NATIVE else {})}
    if any(_stale(harvest.OUT.with_name(name), digest) for name, digest in want.items()):
        return False
    have, types = _types_have(), _per_kext(_digest(("infer",), CHECKS))
    return infer.STORE.exists() and all(have.get(b) == types[b] for b in types)


def _ensure(force, defer):
    match, layouts, seen = _digests()
    native = None
    if PORT.NATIVE:                                                                       # 和别的几份互不依赖：另开进程同时算
        from patches.lib.epitaxy.classes import witness
        from patches.lib.parallel import Task
        store = witness.STORE
        if force or _stale(store, seen):
            print("[*] 生成派生数据 native.json …", flush=True)
            native = Task()
            process = native.start(witness.make)
    steps = (("pairs.json", _pairs, match), ("match.json", _match, match), ("datamap.json", _datamap, match), ("layouts.json", _layouts, layouts))
    both = [harvest.OUT.with_name(n) for n in ("pairs.json", "match.json")]
    if force or _stale(both[0], match):
        print("[*] 生成派生数据 pairs.json、match.json …", flush=True)
        for path in both:
            path.unlink(missing_ok=True)
            path.with_suffix(".stamp").unlink(missing_ok=True)
        from patches.lib.epitaxy.classes.images import K13
        from patches.lib.epitaxy.classes.rewrite_classes import Registry
        from patches.lib.parallel import Task
        matching = Task()
        started = matching.start(_pairs_and_match)
        Registry.warm13(K13())                                                             # 后面几份都要用、又不用等函数对应的，趁这时候算
        matching.result()
        started.join()
        for path in both:
            path.with_suffix(".stamp").write_text(match)
        steps, force = steps[2:], True
    if native:
        native.result()
        process.join()
        store.with_suffix(".stamp").write_text(seen)
    aside = None
    for name, make, digest in steps:
        if name == "datamap.json" and PORT.SPLIT_OLD:       # 数据按段整块搬，不用逐个对象找对应
            continue
        path = harvest.OUT.with_name(name)
        stamp = path.with_suffix(".stamp")
        if force or _stale(path, digest):
            print(f"[*] 生成派生数据 {name} …", flush=True)
            path.unlink(missing_ok=True)
            stamp.unlink(missing_ok=True)
            if name == "datamap.json":                      # 后面两份用不到它：另开进程同时算
                from patches.lib.parallel import Task
                task = Task()
                aside = task, task.start(make), stamp, digest
            else:
                make()
                stamp.write_text(digest)
            force = True
    types = _ensure_types(force, defer)
    if aside:
        task, process, stamp, digest = aside
        task.result()
        process.join()
        stamp.write_text(digest)
    return types


def _types_have():
    """receivers.json 里现有的指纹 {kext: 指纹}。"""
    from patches.lib.epitaxy.classes import infer
    try:
        have = json.loads(infer.STORE.with_suffix(".stamp").read_text()) if infer.STORE.exists() else {}
    except (FileNotFoundError, ValueError):
        return {}
    return have if isinstance(have, dict) else {}


def _ensure_types(force, defer):
    """指针类型按 kext 分别失效：只重算源码、公用配置或自己那几行种子变了的。"""
    from patches.lib.epitaxy.classes import infer
    path, stamp = infer.STORE, infer.STORE.with_suffix(".stamp")
    want = _per_kext(_digest(("infer",), CHECKS))
    have = {} if force else _types_have()
    old = [b for b in want if have.get(b) != want[b]]
    if not old:
        return None
    print(f"[*] 生成派生数据 {path.name}（{len(old)}/{len(want)} 个 kext）…", flush=True)
    stamp.unlink(missing_ok=True)
    if force:
        path.unlink(missing_ok=True)
    if defer:
        return json.dumps(want)
    infer.main([*old, "--write"])
    stamp.write_text(json.dumps(want))


def finish(stores, digest):
    """边搬边算出来的指针类型 {bundle: store} 写回缓存。"""
    from patches.lib.epitaxy.classes import infer
    infer.save(stores)
    put(infer.STORE.with_suffix(".stamp"), digest)


if __name__ == "__main__":
    ensure("--force" in sys.argv[1:])
