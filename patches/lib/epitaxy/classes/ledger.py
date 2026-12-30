"""漏改账本：列出"引擎没有结论"的访问。改写计划只记录改了什么；这里记录没改、又说不清为什么没改的，每次合成都写进产物目录的 ledger.json。

五类：
- 字段：基址类型不明，而它访问的偏移在某个已知类里是要移位的（真可能漏改）；
- 没见过的字段：基址类型不明，偏移哪个已知类都没用过，装得下它的类里却有要移位的（N56 13 耳机总线读父类的 +0x140，13 是 +0x148），只有配置开了 STRICT_FIELDS 才查；
- 类型矛盾：类型已知，但访问偏移超出那个类的大小（类型一定认错了）；
- 虚调用：引擎自己报的 unknown；
- 猜测：接收者不明、候选类的槽映射又不一致，按多数规则取的（上机：AGXInvalidChannel 的 init 猜成 34→35，实际 36，调进了相邻的虚函数）。
有偏移的虚调用和"无论是哪个类都要移位"的字段必须有定论，否则合成报错（open_items）；其余只报告。
定论的写法：要改的写接收者类型（rewrite.SITE_SEEDS / infer.MANUAL），不用改的连同理由写进 SETTLED。
"""
import struct
import numpy as np

from patches.lib.epitaxy import isa
from patches.lib.epitaxy.classes import port
from patches.lib.epitaxy.classes.infer import Fields
from patches.lib.kernel.merged_kc import va_of

PORT = port.current()


def _depends(kernel, bundle, seen=None):
    seen = {bundle} if seen is None else seen
    for d in kernel.kexts.get(bundle, {}).get("OSBundleLibraries", {}):
        if d not in seen and d in kernel.kexts:
            seen.add(d)
            _depends(kernel, d, seen)
    return seen


def touched(plan, reg, bundle):
    """这个 kext 确实碰得到的类：引用过元类、直接调过方法、推出过这种接收者（及其父类），以及这些类所在 kext 的其他类
    （可能经接口传出来，上机的 IOUSBHostPipe 就是）。内核本体的类太多，只算前一半。"""
    k12, stub = reg.k12, reg.k12.stub(bundle)
    refs = {t for t, *_ in k12.kc.adrp_uses(stub)}
    for t in list(refs):
        try:
            refs.add(va_of(struct.unpack("<Q", k12.kernel.read(t, 8))[0]))
        except ValueError:
            pass
    calls = {isa.branch_target(x, base + 4 * i) & (1 << 64) - 1 for base, raw in k12.code(bundle)
             for i, x in enumerate(np.frombuffer(raw[:len(raw) & ~3], "<u4").tolist()) if x >> 26 in (5, 0x25)}
    direct = {r.receiver for r in plan if r.receiver}
    for n, info in reg.info12.items():
        if n in direct:
            continue
        table, up = reg.vt12(n), reg.parent(n) and reg.vt12(reg.parent(n))
        inherited = up[1] if up else ()
        if info["meta"] in refs or table and any(f in calls and not (i < len(inherited) and inherited[i] == f) for i, f in enumerate(table[1])):
            direct.add(n)
    direct |= {c for n in direct if n in reg.info12 for c in reg.chain(n)}
    kexts = {reg.info12[n]["owner"] for n in direct if n in reg.info12} - {"kernel", None}
    return direct | {n for n, info in reg.info12.items() if info["owner"] in kexts}


def outsiders(plan, reg, bundle, eng=None, twin=None):
    """接收者不明的虚调用，拿碰得到的类（不只本 kext 自己的）的槽映射来比：有哪个类会得出别的槽号。新内核里的近亲同一处也取这个槽就算定论。
    上机：IOUSBHostPipe 的槽 34 在 13 是 37，本 kext 没有它的类型信息，"候选一致"取成了 35。"""
    owners = {d for d in _depends(reg.k12.kernel, bundle) if not d.startswith("com.apple.kpi")} | {"kernel"}
    absent = PORT.ABSENT["*"] | PORT.ABSENT.get(bundle, set())
    near = touched(plan, reg, bundle)
    maps = {n: m for n, i in reg.info12.items() if i.get("owner") in owners and i.get("owner") != bundle
            and not any(c in absent for c in reg.chain(n)) for m in (reg.slot_map(n),) if m}
    out = []
    for r in plan:
        s = r.old_off // 8
        known = r.receiver and reg.vt12(r.receiver)                       # 只认出基类、槽号却超出它的虚表：其实是哪个子类不知道
        if r.kind != "vcall" or r.receiver is not None and not (known and s >= len(known[1])) or r.old_off < 0x60 or r.address in PORT.SETTLED_CALLS:
            continue
        if twin and twin.slot(r.address) == r.new_off:
            continue
        bad = [n for n, m in maps.items() if (n in near or r.receiver) and m[1] > s and m[0].get(s, (None,))[0] != r.new_off // 8]
        bad = [n for n in bad if not r.receiver or r.receiver in reg.chain(n) and reg.info12[n]["owner"] != "kernel"]      # 内核自己的那些（OSKext、NVRAM 等）驱动碰到了会有引用
        bad = [n for n in bad if not any(c in bad for c in reg.chain(n)[1:])]
        if bad:
            out.append(dict(site=hex(r.address), old=r.old_off, new=r.new_off, classes=bad, source=_origin(eng, r.address)))
    return out


def _shift(reg, cls, off):
    table, _ = reg.layout(cls)
    return next((d for lo, hi, d, _ in table if lo <= off < hi), 0) if table else 0


def _origin(eng, pc):
    if eng is None:
        return []
    return sorted({_source(eng, v[:2]) if v[0] in "en" else f"{v[0]} {v[1]:#x}" if isinstance(v[1], int) else str(v[:2])
                   for v in eng.bases.get(pc, ()) if v and len(v) > 1})


def _source(eng, ident):
    kind, where = ident
    if kind == "e":
        return f"函数 {where[0]:#x} 的参数 {where[1]}"
    if kind == "n":
        return f"{where:#x} 的返回值（{eng.nsrc.get(where)}）"
    d = eng.code.dec(where)
    owners = sorted({v[1] if v[0] in ("o", "x") else v[0] for v in eng.bases.get(where, ()) if v})
    return f"{where:#x} 从 {'/'.join(map(str, owners)) or '?'} 的 {d[5]:#x} 取出" if isinstance(d[5], int) else f"{where:#x} 取出"


def collect(plan, eng, bundle=None, twin=None):
    if eng is None or bundle in PORT.IDLE:
        return dict(fields=[], blind=[], conflicts=[], vcalls=[], guesses=[], plains=[], outsiders=[], dropped=[])
    reg, done = eng.reg, {r.address for r in plan}
    known = Fields(eng)
    fields, blind = [], []
    for ident, accesses in known.spots().items():
        left = {k: sorted(pc for pc in pcs if pc not in done) for k, pcs in accesses.items() if k[0] >= 0x10}
        left = {k: v for k, v in left.items() if v}
        if not left:
            continue
        top = max(k[0] for k in left)
        fit = [c for c in known.classes if (reg.size12(c) or 1 << 30) > top and all(known.valid[c].get(k) for k in left)]
        moved = {c: {hex(k[0]): _shift(reg, c, k[0]) for k in left if _shift(reg, c, k[0])} for c in fit}
        moved = {c: m for c, m in moved.items() if m}
        if PORT.STRICT_FIELDS and not fit:                                                     # 这个字段哪个类都没用过：看装得下它的类里有没有要移位的
            wide = {c: {hex(k[0]): _shift(reg, c, k[0]) for k in left if _shift(reg, c, k[0])} for c in known.classes if (reg.size12(c) or 0) > top}
            wide = {c: m for c, m in wide.items() if m}
            if wide:
                blind.append(dict(source=_source(eng, ident), sites=[f"{pc:#x}+{k[0]:#x}" for k, v in sorted(left.items()) for pc in v], if_class=wide))
        if moved:
            fields.append(dict(source=_source(eng, ident), object=ident in known.callable, only=len(moved) == len(fit),
                               sites=[f"{pc:#x}+{k[0]:#x}" for k, v in sorted(left.items()) for pc in v], if_class=moved))
    conflicts = [dict(site=hex(pc), cls=cls, off=hex(off), size=reg.size12(cls))
                 for pc, sites in sorted(eng.field_sites.items()) for cls, off, _, kind, _ in sites
                 if kind == "o" and reg.size12(cls) and off >= reg.size12(cls)]
    vcalls = [dict(site=hex(u["address"]), off=u.get("off"), reason=u["reason"]) for u in plan.unknown]
    guesses = []
    for r in plan:
        if r.kind == "vcall" and r.basis.startswith("猜测"):
            loads = {w[1] for v in eng.bases.get(r.address, ()) if v and v[0] == "a" for w in eng.bases.get(v[1], ()) if w and w[0] == "p" and w[1]}
            src = {(o[1], eng.code.dec(pc)[5]) for pc in loads for o in eng.bases.get(pc, ()) if o and o[0] == "o"}
            why = PORT.SETTLED_CALLS.get(r.address) or next((w for (c, off), w in PORT.SETTLED_FIELDS.items() if src and all(o == off and c in reg.chain(k) for k, o in src)), None)
            guesses.append(dict(site=hex(r.address), old=r.old_off, new=r.new_off, source=sorted(f"{c}+{o:#x}" for c, o in src), settled=why))
    from patches.lib.epitaxy.classes import data
    plains = [dict(vt=hex(vt), slots=n, settled=PORT.SETTLED_PLAIN.get(vt)) for vt in eng.plain
              if (n := data.vtable_extent(reg.k12.kernel, vt) or 0) > 12]
    fields.sort(key=lambda f: (not f["only"], not f["object"], f["source"]))
    return dict(fields=fields, blind=blind, conflicts=conflicts, vcalls=vcalls, guesses=guesses, plains=plains,
                outsiders=outsiders(plan, reg, bundle, eng, twin) if bundle else [],
                dropped=[dict(site=hex(u["address"]), reason=u["reason"]) for u in plan.field_unknown if u["address"] not in PORT.SETTLED])


def open_items(led):
    """还没有定论、必须查清的访问。"""
    out = [f"虚调用 {v['site']} 槽偏移 {v['off']:#x}：{v['reason']}" for v in led["vcalls"] if v["off"] is not None and int(v["site"], 16) not in PORT.SETTLED_CALLS]
    out += [f"字段 {f['site']}：{f['reason']}" for f in led["dropped"]]
    out += [f"虚调用 {g['site']} 槽偏移 {g['old']:#x}→{g['new']:#x} 是猜的，出处 {' '.join(g['source']) or '不明'}" for g in led["guesses"] if not g["settled"]]
    out += [f"虚调用 {o['site']} 槽偏移 {o['old']:#x}→{o['new']:#x}：若接收者是 {' 或 '.join(o['classes'][:4])} 就错了" for o in led["outsiders"]]
    out += [f"私有类虚表 {p['vt']}（{p['slots']} 槽）没查清流向" for p in led["plains"] if not p["settled"]]
    for f in led["fields"]:
        sites = [s for s in f["sites"] if int(s.split("+")[0], 16) not in PORT.SETTLED]
        if f["only"] and sites:
            out.append(f"字段 {f['source']}：{' '.join(sites[:6])} {f['if_class']}")
    for f in led["blind"]:
        sites = [s for s in f["sites"] if int(s.split("+")[0], 16) not in PORT.SETTLED]
        if sites:
            out.append(f"字段 {f['source']}：{' '.join(sites[:6])} 哪个类都没用过，要移位的有 {dict(list(f['if_class'].items())[:4])}")
    return out


def summary(led):
    sure = sum(1 for f in led["fields"] if f["only"])
    return f"字段 {len(led['fields'])}（其中无论是哪个类都要移位的 {sure}）、类型矛盾 {len(led['conflicts'])}、虚调用 {len(led['vcalls'])}、按多数规则取的虚调用 {len(led['guesses'])}（没定论 {sum(1 for g in led['guesses'] if not g['settled'])}）"
