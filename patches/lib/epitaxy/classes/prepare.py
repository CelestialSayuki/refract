"""把合成要用的派生数据备齐：缺哪份算哪份，前一份重算过，后面的跟着重算。构建时自动调用：缺了、或者推它的源码、它读的配置表改过就重算。

pairs.json      harvest + vharvest   两边都有的 kext 里收来的函数对应（和 match.json 由 matching 算，几份配置共用）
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
from pathlib import Path

from patches.lib.epitaxy.classes import harvest, matching, port, sources
from patches.lib.parallel import put, shared

PORT = port.current()


def _datamap():
    from patches.lib.epitaxy.classes import datamap
    datamap.main([])


def _layouts():
    from patches.lib.epitaxy.classes import layouts
    layouts.main()


# 移植配置里只有改写、审查才读的表：改它们不影响前四份（函数、数据、布局）
TYPING = {"SITE_SEEDS", "RECEIVER_SEEDS", "RET_SEEDS", "FIELD_PRIOR", "FIELD_SEEDS", "STRUCT_TYPES", "CALL_SEEDS", "LOAD_SEEDS", "EXT_RET", "SLOT_RET", "MANUAL"}
CHECKS = {"SETTLED", "SETTLED_FIELDS", "SETTLED_CALLS", "SETTLED_PLAIN", "ACCEPTED", "WORDS", "GROWN_STACK", "IDLE"}      # 只有账本、审查和最后改指令时读


LAYOUT = {"FACTS", "MOVED_FIELDS", "INNER_FIELDS", "KEPT_VSLOTS", "GONE_SLOTS", "DIRECT", "NEW_SLOTS", "INTERFACES", "CALL_AFTER", "UNBORN"}      # 字段和槽号：不影响函数配对

def _digest(names, skip, without=()):
    """(源码和原始输入的指纹, {这些源码会读的配置表: 取值})。"""
    text = sources.engine(*names, without=(*without, "steps"))
    words = set(re.findall(r"\bPORT\.([A-Z][A-Z0-9_]+)", text))
    facts = {k: v for k, v in PORT.values(words - skip).items()}
    if "STEPS" in facts and PORT.STEPS:                                                    # 版本差异表怎么盖上去的
        from patches.lib.epitaxy.classes import steps
        text += inspect.getsource(steps.slot_map) + inspect.getsource(steps.overlay)
    if "harvest" in names:
        facts["SAME_AS"] = PORT.SAME_AS
    facts.setdefault("MANUAL", {a: to for a, to in PORT.MANUAL.items() if isinstance(a, int)})
    return hashlib.sha1(text.encode()).hexdigest(), facts


def _stamp(digest):
    return sources.stamp(*digest)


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


def ensure(force=False, defer=False, only=None):
    """defer：指针类型（receivers.json）过期时不在这里算，返回它的指纹，由调用者边搬边算，再用 finish 收尾。
    only：只备齐函数对应和这几份。"""
    return shared(harvest.OUT.with_name(".prepare.lock"), lambda: not force and _fresh(only), lambda: _ensure(force, defer, only))


def staged(aside, meanwhile):
    """同 ensure(defer=True)，但先备齐用不到版本差异表的（它多半还在后台算），接着跑 meanwhile()，再备其余的。返回 (指纹, meanwhile 的结果)。
    aside()：函数对应备齐、数据对应还在后台算时跑。
    只拿一次锁：分两次调 ensure 的话，两个构建各占着读锁等对方放手，谁也走不下去。"""
    first, done = ("datamap.json",), []

    def fresh():
        if not _fresh(first):
            return False
        done.append(meanwhile())
        return _fresh(None)

    def make():
        if not done:
            _ensure(False, False, first, aside)
            done.append(meanwhile())
        return _ensure(False, True, None)
    return shared(harvest.OUT.with_name(".prepare.lock"), fresh, make), done[0]


def _digests(only=None):
    """{文件名: 指纹}。only 之外的不算（取布局要用的配置可能要等差异表）。"""
    match = _stamp(_digest(("harvest", "vharvest", "datamap"), TYPING | CHECKS | LAYOUT))
    out = {"pairs.json": match, "match.json": match}
    if not PORT.SPLIT_OLD:                                                                # 旧内核分段的，数据按段整块搬，不用逐个对象找对应
        out["datamap.json"] = match
    if only is None or "layouts.json" in only:
        out["layouts.json"] = _stamp(_digest(("layouts", "rewrite_classes"), TYPING | CHECKS, without=("rewrite", "infer", "rewrite_flow")))
    if PORT.NATIVE:
        from patches.lib.epitaxy.classes import witness
        out["native.json"] = hashlib.sha1((match + sources.flat(Path(PORT.NATIVE))).encode() + Path(witness.__file__).read_bytes()).hexdigest()
    return out if only is None else {k: v for k, v in out.items() if k in ("pairs.json", "match.json", *only)}


def _stale(path, digest):
    stamp = path.with_suffix(".stamp")
    return not path.exists() or not stamp.exists() or stamp.read_text() != digest


def _fresh(only):
    """全部现成。"""
    from patches.lib.epitaxy.classes import infer
    if any(_stale(harvest.OUT.with_name(name), digest) for name, digest in _digests(only).items()):
        return False
    if only is not None:
        return True
    have, types = _types_have(), _per_kext(_digest(("infer",), CHECKS))
    return infer.STORE.exists() and all(have.get(b) == types[b] for b in types)


def _ensure(force, defer, only, meanwhile=lambda: None):
    want = _digests(only)
    match, aside = want["match.json"], []

    def begin(name, make):                                                                # 和别的几份互不依赖的：另开进程同时算
        from patches.lib.parallel import Task
        print(f"[*] 生成派生数据 {name} …", flush=True)
        task, stamp = Task(), harvest.OUT.with_name(name).with_suffix(".stamp")
        stamp.unlink(missing_ok=True)
        aside.append((task, task.start(make), stamp, want[name]))
    from patches.lib.epitaxy.classes.images import K12, K13
    both = [harvest.OUT.with_name(n) for n in ("pairs.json", "match.json")]
    again = force or any(_stale(path, match) for path in both)
    found = matching.ahead(**{k: getattr(PORT, k) for k in matching.FACTS}) if again else None
    if "native.json" in want and (force or _stale(harvest.OUT.with_name("native.json"), want["native.json"])):
        from patches.lib.epitaxy.classes import witness
        harvest.view(K13(PORT.NATIVE))                                                     # 对照的两个进程和之后改写都要用，让它们继承
        begin("native.json", witness.make)
    if again:
        print("[*] 生成派生数据 pairs.json、match.json …", flush=True)
        for path in both:
            path.with_suffix(".stamp").unlink(missing_ok=True)
        from patches.lib.epitaxy.classes.rewrite_classes import Registry
        Registry.warm13(K13())                                                             # 后面几份都要用、又不用等函数对应的，趁这时候算
        Registry.warm12(K12())
        for kernel in (K12(), K13()):
            harvest.view(kernel)
        found = found()
        for name in matching.FILES:
            put(harvest.OUT.with_name(name), (found / name).read_text())
        for path in both:
            path.with_suffix(".stamp").write_text(match)
        force = True
    if "datamap.json" in want and (force or _stale(harvest.OUT.with_name("datamap.json"), match)):
        begin("datamap.json", _datamap)
    path = harvest.OUT.with_name("layouts.json")
    if "layouts.json" in want and (force or _stale(path, want["layouts.json"])):
        print("[*] 生成派生数据 layouts.json …", flush=True)
        path.with_suffix(".stamp").unlink(missing_ok=True)
        _layouts()
        path.with_suffix(".stamp").write_text(want["layouts.json"])
        force = True
    types = _ensure_types(force, defer) if only is None else None
    meanwhile()
    for task, process, stamp, digest in aside:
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
