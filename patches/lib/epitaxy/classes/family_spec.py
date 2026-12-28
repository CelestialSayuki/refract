"""把 autospec（类/init/kmod）和 objects（字符串/数据块/GOT）拼成 family_build 要的成员 spec，并定义各个家族。

FAMILIES[名字] = dict(members=[bundle…]（基类所在的在前）, rename_classes=[bundle…]（这些 kext 里的类整体改名避免和 13 同名类冲突）,
                      rename_bundles={旧 id: 新 id}, depends={bundle: [它依赖的成员]}, suffix="A7")
"""
import copy
import json
from functools import lru_cache
from pathlib import Path

from patches.lib.epitaxy.classes import port
from patches.lib.epitaxy.classes import autospec, objects
from patches.lib.epitaxy.classes.family import metaclasses12
from patches.lib.epitaxy.classes.family_build import DATAMAP
from patches.lib.epitaxy.classes.images import K12, K13
from patches.lib.parallel import put

PORT = port.current()


_BOUNDS = None


def _boundaries(k12):
    """可能的对象起点：所有代码引用 + 所有链式指针槽的目标（排序）。"""
    global _BOUNDS
    if _BOUNDS is None:
        import struct
        from patches.lib.kernel.merged_kc import va_of
        pts = set(objects._refs())
        for a in k12.kc.pointer_slots():
            try:
                pts.add(va_of(struct.unpack("<Q", k12.kernel.read(a, 8))[0]))
            except ValueError:
                pass
        _BOUNDS = sorted(pts)
    return _BOUNDS


_OWNERS13 = None


def owners13(k13):
    """13 里已有的类名 → 定义它的 bundle 列表（内核本体记 "<kernel>"），缓存到 ipsw/cache/derived/j72-ios13/owners13.json。"""
    global _OWNERS13
    if _OWNERS13 is None:
        from patches.lib.epitaxy.classes.classsizes import sizes
        path = DATAMAP.parent / "owners13.json"
        key = [Path(PORT.K13_PATH).stat().st_size, Path(PORT.K13_PATH).stat().st_mtime_ns, repr(PORT.CTOR13), sorted(k13.kexts)]       # 换了内核、或配置里去掉的 kext 变了，就重算
        saved = json.loads(path.read_text()) if path.exists() else {}
        if saved.get("key") == key:
            _OWNERS13 = saved["owners"]
        else:
            owners = {}
            for b in k13.kexts:
                c = k13.code(b)
                if c:
                    for n in sizes(k13, PORT.CTOR13, c, k13.stub_target):
                        owners.setdefault(n, []).append(b)
            for n in sizes(k13, PORT.CTOR13, [k13.kernel_text()]):
                owners.setdefault(n, []).append("<kernel>")
            put(path, json.dumps(dict(key=key, owners=owners)))
            _OWNERS13 = owners
    return _OWNERS13


def superseded(specs, k13=None):
    """被合成 kext 顶替的 13 kext：类名与合成成员重名的 13 原版（T7000/A8 的同类驱动，A7 上用不到），整个从 KC 的 prelink 信息里剥掉。
    和内核本体重名的剥不掉，直接报错。"""
    owners = owners13(k13 or K13())
    out = {}
    for bundle, spec in specs:
        for c in spec["classes"]:
            if c["name"] in spec.get("rename", {}):
                continue
            for o in owners.get(c["name"], []):
                if o == "<kernel>":
                    raise ValueError(f"{bundle} 的类 {c['name']} 与新内核本体重名，无法剥离")
                out.setdefault(o, []).append(c["name"])
    return out


def _close_objects(k12, spec):
    """数据块里的指针若指向固件区/只读常量区里还没搬的对象，把它补成数据块（范围到下一个对象起点，最多 1MB）。"""
    import bisect
    import struct
    from patches.lib.kernel.merged_kc import va_of
    sections = objects._sections(k12)
    pointers = k12.kc.pointer_slots()
    bounds = _boundaries(k12)
    for _ in range(6):
        have = sorted(spec["blobs"] + spec["data"])
        added = False
        for lo, hi in list(have):
            for a in range(lo, hi, 8):
                if a not in pointers:
                    continue
                try:
                    t = va_of(struct.unpack("<Q", k12.kernel.read(a, 8))[0])
                except ValueError:
                    continue
                name = objects.section_of(sections, t)
                if name not in ("__DATA.__firmware", "__TEXT.__const") or any(l <= t < h for l, h in have):
                    continue
                i = bisect.bisect_right(bounds, t)
                end = bounds[i] if i < len(bounds) else t + 0x1000
                sec_end = next(h for l, h, n in sections if n == name)
                end = min(end, sec_end, t + 0x100000)
                (spec["data"] if name == "__DATA.__firmware" else spec["blobs"]).append((t, end))      # 固件区要可写（IOP 在自己的镜像里写 bss，搬进只读 __TEXT 会被 KTRR 挡掉）
                have.append((t, end))
                added = True
        if not added:
            break


def _close_strings(k12, spec):
    """搬迁的数据块里的指针若指向 __TEXT.__cstring 里的串（只经表引用，代码没直接用），把串补进 strings。"""
    from patches.lib.kernel.merged_kc import va_of
    import struct
    sections = objects._sections(k12)
    pointers = k12.kc.pointer_slots()
    for value in spec["got"].values():                           # GOT 槽里直接放的串指针（只经表引用）
        if objects.section_of(sections, value) == "__TEXT.__cstring" and value not in spec["strings"] and objects._is_cstring(k12, value):
            raw = k12.kernel.read(value, 1024)
            spec["strings"][value] = raw[:raw.index(b"\0") + 1]
    for lo, hi in spec["blobs"] + spec["data"]:
        for a in range(lo, hi, 8):
            if a not in pointers:
                continue
            try:
                t = va_of(struct.unpack("<Q", k12.kernel.read(a, 8))[0])
            except ValueError:
                continue
            if objects.section_of(sections, t) == "__TEXT.__cstring" and t not in spec["strings"] and objects._is_cstring(k12, t):
                raw = k12.kernel.read(t, 1024)
                spec["strings"][t] = raw[:raw.index(b"\0") + 1]


@lru_cache(maxsize=None)
def _derived_of(bundle):
    return autospec.derive(bundle, registry().k12, registry().k13)


def _ported_bundles():
    out = set()
    for name in PORT.ORDER:
        out |= set((PORT.FAMILIES.get(name) or dict(members=[name]))["members"])
    return out


@lru_cache(maxsize=1)
def _ported_classes():
    """12 元类对象 → (成员, 类)：J72 全部成员。"""
    return {c["meta_object"]: (b, c) for b in sorted(_ported_bundles()) for c in _derived_of(b)["classes"]}


def registry():
    from patches.lib.epitaxy.classes.rewrite import context
    return context().reg


def _base(bundle, c):
    """类 c 的虚表接在谁后面：{"family": 12 虚表}（合成出来的类），或 13 原版类的 base12/base12_n/base13/base13_n/owner。
    没有类虚表的父类（抽象类）越过去接它的父类：它新增的槽就在 c 的虚表里。13 的虚表按类名（getMetaClass）取，不按长相猜。"""
    while True:
        base = c["base"]
        if "of" in base:
            c = _derived_of(bundle)["classes"][base["of"]]
        elif base["meta"] in _ported_classes():
            bundle, c = _ported_classes()[base["meta"]]
        else:
            reg = registry()
            name = base["external"] or reg.meta12.get(base["meta"])
            old, new = reg.vt12(name), reg.vt13(name)
            if not old or not new:
                raise ValueError(f"{bundle}: {c['name']} 的基类 {name} 在 {'新内核' if old else '旧内核'} 里找不到虚表")
            return dict(base12=old[0], base12_n=len(old[1]), base13=new[0] - 16, base13_n=len(new[1]), owner=reg.info12[name]["owner"])
        if c["vtable"]:
            return {"family": c["vtable"]}


@lru_cache(maxsize=1)
def _keep13():
    """J72 成员的基类落在 13 的哪些 kext 里：这些 13 kext 不能剥。"""
    return {base["owner"] for b in _ported_bundles() for c in _derived_of(b)["classes"] if c["vtable"]
            for base in (_base(b, c),) if base.get("owner", "kernel") != "kernel"}


_READ = {}                                                               # prepare 先分析好的 {成员: objects.analyze 的结果}，取一次就拿走（后面会改）


def _families(order=None):
    for name in order or PORT.ORDER:
        yield name, PORT.FAMILIES.get(name) or dict(members=[name], rename_classes=[], rename_bundles={}, depends={}, suffix="A7")


def prepare():
    """只看旧内核、只要函数配对的先算好，趁数据对应（datamap）还在算。算不出来的留给 all_specs 报。"""
    k12 = K12()
    _boundaries(k12)
    for _, family in _families():
        try:
            _READ[tuple(family["members"])] = objects.analyze(family["members"], k12)
            for bundle in family["members"]:
                _derived_of(bundle)
        except Exception:                                        # noqa: BLE001
            continue


def member_specs(family, k12=None, k13=None):
    k12, k13 = k12 or K12(), k13 or K13()
    obj = _READ.pop(tuple(family["members"]), None) or objects.analyze(family["members"], k12)
    datamap = json.loads(DATAMAP.read_text())
    derived = {b: copy.deepcopy(_derived_of(b)) for b in family["members"]}              # 下面要改 base，别动共用的那份
    specs = []
    for bundle in family["members"]:
        d, o = derived[bundle], obj[bundle]
        rename = {}
        if bundle in family["rename_classes"]:
            rename = {c["name"]: c["name"] + family["suffix"] for c in d["classes"]}
        else:                                                    # 与"必须留着的 13 kext"（别的成员的基类在里面）同名的类改名，其余同名的由 superseded 把 13 原版剥掉
            owners, keep = owners13(k13), _keep13()
            rename = {c["name"]: c["name"] + family["suffix"] for c in d["classes"] if keep & set(owners.get(c["name"], []))}
        taken = set()
        for c in d["classes"]:
            taken |= {c["vtable"], c["meta"]["vtable"], c["meta_object"]}
            if c["vtable"] is None:
                continue
            if "of" not in c["base"] or not d["classes"][c["base"]["of"]]["vtable"]:
                c["base"] = _base(bundle, c)
        vt_ranges = [(c["vtable"], c["vtable"] + 16 + 8 * c["slots"]) for dd in derived.values() for c in dd["classes"] if c["vtable"]] + \
                    [(c["meta"]["vtable"], c["meta"]["vtable"] + 16 + 8 * c["meta"]["slots"]) for dd in derived.values() for c in dd["classes"]]

        def inside_vtable(a):
            return any(lo <= a < hi for lo, hi in vt_ranges)
        all_meta = {m for dd in derived.values() for m in (c["meta_object"] for c in dd["classes"])}
        mapped = set(metaclasses12(k12)) | {int(a, 16) for a in datamap["pairs"]}         # 别家的元类对象、已有 13 对应的数据：不是本 kext 自己的数据，别当对象拷一份（拷了父类指针就指到空内存，OSDynamicCast 沿链找不到 IOService）
        # 已有 13 对应的数据（含被保留的 13 原版类的虚表，如 IOAccelTask）不拷一份：拷出来是"12 布局 + 13 函数"的虚表，
        # 而直接读保留类虚表的代码（_kept_direct）已按 13 虚表把 ldr 偏移换成 13 槽号，两者叠加会多走一槽（实测 AGXG3 调 IOAccelTask 虚表槽 init 落到了下一槽的函数，panic）
        reg = registry()
        kept = {vt for vt, name in reg.vt_name12.items() if PORT.staged and reg.info12[name]["owner"] not in _ported_bundles() and reg.vt13(name)}
        blobs = [(lo, hi) for lo, hi in o["blobs"] if not inside_vtable(lo) and f"{lo:#x}" not in datamap["pairs"] and lo not in kept]
        # datamap：内核里 8/4/16 字节字面量按值搬（引用它的是内核本体也在用的常量池）
        for a in o["kernel_refs"] + o["other_refs"]:
            if f"{a:#x}" in datamap["literals"] and f"{a:#x}" not in datamap["pairs"]:
                blobs.append((a, a + datamap["literals"][f"{a:#x}"]))
        got13 = {a: int(datamap["got13"][f"{a:#x}"][0], 16) for a in o["got"] if f"{a:#x}" in datamap["got13"]}
        spec = dict(
            classes=d["classes"], init=d["init"], term=d["term"], kmod_version=d["kmod_version"],
            kmod_start=d["kmod_start"], kmod_stop=d["kmod_stop"],
            strings=o["strings"],
            blobs=blobs, got13=got13,
            data=[(lo, hi) for lo, hi in o["data"] if lo not in all_meta and lo not in mapped],
            got=o["got"], rename=rename, depends=family["depends"].get(bundle, []),
            bundle_id=family["rename_bundles"].get(bundle, bundle),
        )
        _close_objects(k12, spec)
        _close_strings(k12, spec)
        spec["_derived_unresolved"] = d["unresolved"]
        spec["_kernel_refs"] = o["kernel_refs"]
        spec["_other_refs"] = o["other_refs"]
        specs.append((bundle, spec))
    return specs


def members():
    """J72 全部成员 kext。"""
    return [b for name in PORT.ORDER for b in (PORT.FAMILIES.get(name) or {"members": [name]})["members"]]


def all_specs(order=None, k12=None, k13=None):
    """J72 全部成员 spec 与 bundle 改名表。单个家族解析失败的不进来，记在 skipped 里（原因文本）。"""
    k12, k13 = k12 or K12(), k13 or K13()
    specs, renames, skipped = [], {}, {}
    for name, family in _families(order):
        try:
            got = member_specs(family, k12, k13)
        except Exception as e:                                   # 基类解不出等
            skipped[name] = f"{type(e).__name__}: {e}"
            continue
        bad = [b for b, sp in got if any("external" in c["base"] for c in sp["classes"] if c["vtable"])]
        if bad:
            skipped[name] = "基类未解：" + "; ".join(u for _, sp in got for u in sp["_derived_unresolved"] if "按无虚表处理" not in u)
            continue
        specs += got
        renames.update(family["rename_bundles"])
    return specs, renames, skipped
