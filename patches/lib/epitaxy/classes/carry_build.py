"""按当前移植配置的 ORDER，把旧内核里的 kext 逐个搬进新内核。纯离线。

    REFRACT_PORT=<facts> python3 -m patches.lib.epitaxy.classes.carry_build [--keep-going] <新内核> <输出目录>

--keep-going：搬不动的跳过，原因写进 port.json 的 failed（摸底用；正式构建不要加）。
"""
import json
import struct
import sys
import traceback
from pathlib import Path

from patches.lib.kernel.image import Kernel
from patches.lib.epitaxy import emit, relocate, show
from patches.lib.epitaxy.classes import infer, port, prepare, rewrite
from patches.lib.epitaxy.classes.carry import Carry, known, leftovers
from patches.lib.epitaxy.classes.images import K12
from patches.lib.epitaxy.classes.kc import KC, KERNEL, Resolver, imports
from patches.lib.epitaxy.classes.transplant import HOSTS_BY_KIND, _alloc, _claims, jump_tables, library_fits, transplant_kext
from patches.lib.parallel import Task, relay

PORT = port.current()


def _libraries(k, data, bundle, extra):
    """给搬进来的 kext 补依赖：父类在 KEPT_IN 指的 kext 里，它得先启动、先注册。"""
    xml = k.xml
    lo = xml.rfind(b"<dict>", 0, xml.index(b"<string>" + bundle.encode() + b"</string>"))
    at = xml.index(b"<key>OSBundleLibraries</key><dict>", lo) + len(b"<key>OSBundleLibraries</key><dict>")
    add = b"".join(b"<key>%s</key><string>%s</string>" % (b.encode(), v.encode()) for b, v in extra.items())
    xml = xml[:at] + add + xml[at:]
    for home, version in extra.items():
        # 没写 OSBundleCompatibleVersion 的 kext 不能被依赖，依赖它的整个加载不了（Couldn't alloc class）
        info = k.kexts[home]
        if "OSBundleCompatibleVersion" not in info:       # 插在只有顶层条目才有的键前面
            at = xml.index(b"<key>_PrelinkBundlePath</key><string>%s</string>" % info["_PrelinkBundlePath"].encode())
            xml = xml[:at] + b"<key>OSBundleCompatibleVersion</key><string>%s</string>" % version.encode() + xml[at:]
    emit.store_plist(k, data, xml)


class Shared:
    """各 kext 共用、开工前算好的东西：旧内核、底版，和两者之间的地址对应（后面搬进去的 kext 不影响它）。"""

    def __init__(self, base):
        self.ctx = rewrite.shared()
        self.ctx.warm()
        relocate.warm()
        known(self.ctx)
        self.donor, self.base = KC(PORT.K12_PATH), KC(base)
        self.donor.slots(), self.donor.owner(0)
        self.resolver = Resolver(self.donor, self.base)
        self.resolver.index(KERNEL)
        for kc in (self.donor, self.base):
            self.resolver.refs(kc, KERNEL)

    def resolve(self, va):
        r = self.resolver.resolve(va)
        return r["target"] if r["method"] not in ("none", "ambiguous") else None


def codeless(shared, bundle):
    """没有代码、只有匹配配置的 kext。"""
    return "_PrelinkKmodInfo" not in shared.donor.k.kexts[bundle]


def ready(shared, bundle, typing=None):
    """不用等前面的 kext 就能算的：改写方案、改好指令的旧内核、外部地址。typing：给了就先推这个 kext 的指针类型，记在里面。"""
    twice = shared.ctx.twice(bundle, shared.base.k.kexts)
    if twice:
        raise ValueError(f"{bundle}: 同名类会重复注册，先剥掉 " + "，".join(f"{b}（{len(names)} 个：{names[0]} …）" for b, names in twice.items()))
    if codeless(shared, bundle):
        if typing is not None:
            typing[bundle] = {}
        return None
    analyzed = None
    if typing is not None:
        typing[bundle], analyzed = infer.settle(bundle, shared.ctx)
    carry = Carry(shared.ctx, bundle, analyzed)
    donor = carry.donor(shared.donor)
    outside = imports(donor, bundle)[0]
    for va in outside:
        shared.resolve(va)
    jump_tables(donor.k, bundle)
    carry.used(None), carry.addresses
    return carry, donor, outside


def place(shared, bundle, prepared, current, moved, output_dir):
    """接在前面的 kext 后面搬进去：返回 (新内核路径, 新的 moved, 复核和说明)。"""
    name = bundle.rsplit(".", 1)[1]
    if prepared is None:
        t = Kernel(current)
        data, info = bytearray(t.data), shared.donor.k.kexts[bundle]
        if missing := sorted(set(info.get("OSBundleLibraries", {})) - set(t.kexts)):
            raise ValueError(f"{bundle}: 依赖 {missing} 不在")
        emit.patch_plist(t, data, info, [], compact_added=True, append=True)
        out = output_dir / f"kernel.{name}.raw"
        out.write_bytes(data)
        return out, moved, None
    carry, d, outside = prepared
    carry.moved, t = moved, KC(current, base=shared.base)
    missing = sorted(carry.parents - set(t.k.kexts))
    if missing:
        raise ValueError(f"{bundle}: 父类所在的 {missing} 没有搬成")
    overrides, agree, clash, none = carry.overrides(outside, shared.resolve, t.k)
    for a, *both in clash[:]:                                                             # 两个说法里只有一个还在原来那个 kext 里：就是它
        home = (d.owner(a) or [None])[0]
        stay = [to for to in both if home and (t.owner(to) or [None])[0] == PORT.SAME_AS.get(home, home)]
        if len(stay) == 1:
            overrides[a] = stay[0]
            clash.remove((a, *both))

    found, written, claims = {}, {}, None
    for a in PORT.WRITTEN.keys() & set(outside):
        words = PORT.WRITTEN[a]
        words = d.k.read(a, 4 * words) if isinstance(words, int) else struct.pack(f"<{len(words)}I", *words)
        claims = claims or _claims(t)
        found[a] = _alloc(t, len(words), 16, HOSTS_BY_KIND["code"], claims)[0]
        written[found[a]] = words
    none = [a for a in none if a not in PORT.WRITTEN]
    clash = [c for c in clash if c[0] not in found]
    overrides.update(found)
    for a in none[:]:
        if to := carry.double(a):
            overrides[a] = carry.rebase(to, t.k)
            none.remove(a)
    if clash or none:
        raise ValueError(f"{bundle}: 外部地址\n" + "\n".join([f"  冲突 {a:#x} → {x:#x} / {y:#x}" for a, x, y in clash] + [f"  没有对应 {a:#x}" for a in none]))
    panic = shared.ctx.k13.symbols["_panic"]
    for a, to in overrides.items():
        if a in found or carry._relocated(a) == to:                                              # 前面刚搬进来的，放在扩出来的空间里，不属于任何段
            continue
        old, new = d.owner(a), t.owner(to)
        if not old or not new or old[0] != new[0] and to != panic and a not in PORT.MANUAL and PORT.SAME_AS.get(old[0]) != new[0]:
            raise ValueError(f"{bundle}: {a:#x}（{old}）对到了 {to:#x}（{new}）")
    if written:
        data = bytearray(t.k.data)
        for at, code in written.items():
            lo = t.k.offset(at, len(code))
            data[lo:lo + len(code)] = code
        t = KC(Kernel(current, bytes(data)), base=shared.base)
    needed = {(d.owner(a) or [None])[0] for a in overrides if a not in found}
    libraries = d.k.kexts[bundle].get("OSBundleLibraries", {})
    idle = [b for b in libraries if b in PORT.ORDER and b not in t.k.kexts and b not in needed]    # 旧内核合成时顺手写上、实际没用到的依赖
    dated = {b: t.k.kexts[b]["CFBundleVersion"] for b, need in libraries.items()
             if b in t.k.kexts and not library_fits(t.k.kexts[b], need)}                              # 新内核的兼容版本抬高了：用到的地址都已逐个对上，改写成新版本号
    out = output_dir / f"kernel.{name}.raw"
    layout, data, check = transplant_kext(t, d, bundle, out, overrides, shared.resolver, drop_libraries=[*idle, *dated])
    k = KC(Kernel(out, data), base=shared.base)
    claims = _claims(k)
    data, done = carry.finish(k.k, layout, lambda size, code=False: _alloc(k, size, 16, HOSTS_BY_KIND["code" if code is True else code] if code else ("__PLK_DATA_CONST", "__PRELINK_DATA"), claims)[0])
    homes = {**dated, **{PORT.KEPT_IN[n]: t.k.kexts[PORT.KEPT_IN[n]]["CFBundleVersion"] for n in carry.replaced}}
    if homes:
        data = bytearray(data)
        _libraries(Kernel(out, bytes(data)), data, bundle, homes)
    out.write_bytes(data)
    return out, carry.moved, (carry, check, layout, done, agree, len(overrides))


def checked(bundle, placed, out):
    """写完之后的复核，不挡着后面的 kext。返回说明。"""
    if placed is None:
        return {}
    carry, check, layout, done, agree, supplied = placed
    check()
    left = leftovers(carry, Kernel(out), layout)
    if left:
        raise ValueError(f"{bundle}: 还引用着旧类 {[(hex(a), hex(b)) for a, b in left]}")
    return dict(done, compared=carry.compared, differs=[[hex(x) if isinstance(x, int) else x for x in row] for row in carry.differs],
                against={hex(a): [hex(x) for x in v] for a, v in carry.against.items()}, agree=agree, supplied=supplied)


def build(input_path, output_dir, keep_going=False):
    with show.stage(input_path):
        return _build(input_path, output_dir, keep_going)


def _build(input_path, output_dir, keep_going):
    show.plan(PORT.ORDER)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    relocate.ahead([raw for b in PORT.ORDER if b in K12().kexts for _, raw in K12().code(b)])
    if callable(input_path):                                                         # 底版还要现做：和派生数据同时算
        making = Task()
        process = making.start(input_path)
        digest = prepare.ensure(defer=True)
        rewrite.shared()
        input_path = making.result()
        process.join()
    else:
        digest = prepare.ensure(defer=True)
    show.base(input_path)
    relocate.settle()
    shared, typing = Shared(input_path), {} if digest else None

    def caught(work, *args):
        """(结果, 失败原因)。"""
        try:
            return work(*args), None
        except Exception as e:                                                       # noqa: BLE001
            if not keep_going:
                raise
            return None, f"{type(e).__name__}: {e}" + (f"（{traceback.extract_tb(e.__traceback__)[-1]}）" if not isinstance(e, ValueError) else "")

    def step(bundle, prepared, held):
        if prepared[1]:
            return held, prepared
        done, why = caught(place, shared, bundle, prepared[0], *held, output_dir)
        return (held, (None, why)) if why else (done[:2], ((done[2], done[0]), None))

    def after(bundle, half):
        done = half if half[1] else (checked(bundle, *half[0]), None)                # 复核不过说明搬运本身有错，后面的都建立在它上面：直接停
        show.graft(bundle, **(dict(why=done[1]) if done[1] else dict(n=done[0].get("edits", 0))))
        return *done, typing and typing.get(bundle)
    results, (current, _) = relay(PORT.ORDER, lambda b: caught(ready, shared, b, typing), step, after, (Path(input_path), dict(layout=[], addresses={})),
                                  cost=lambda b: sum(len(raw) for _, raw in shared.ctx.k12.code(b)))
    if digest:
        stores = {b: found for b, (_, _, found) in zip(PORT.ORDER, results) if found is not None}
        if len(stores) == len(PORT.ORDER):
            prepare.finish(stores, digest)
    reports = {b: r for b, (r, why, _) in zip(PORT.ORDER, results) if not why}
    failed = {b: why for b, (_, why, _) in zip(PORT.ORDER, results) if why}
    (output_dir / "port.json").write_text(json.dumps(dict(kexts=reports, failed=failed), indent=1, default=hex, ensure_ascii=False))
    return dict(output_kernel=str(current), kexts=reports, failed=failed)


def report(result):
    for bundle, r in result["kexts"].items():
        print("搬好", bundle, {k: v for k, v in r.items() if k in ("edits", "agree", "supplied", "stopped", "sizes", "tramps", "compared")})
    for bundle, why in result["failed"].items():
        print("没搬", bundle, why[:1500])
    print(result["output_kernel"])


def main(argv):
    report(build(*[a for a in argv if a != "--keep-going"][:2], keep_going="--keep-going" in argv))


if __name__ == "__main__":
    main(sys.argv[1:])
