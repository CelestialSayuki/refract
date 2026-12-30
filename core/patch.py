"""Patch 基类 + 注册表（A + feature 标签的核心）。

一个 Patch 子类 = 一层里的一个步骤，一个文件；步骤按用途收成补丁见 patches/groups.py。requires 补齐依赖，after 安排已选补丁的顺序。

layer  : ibss | ibec | kc | dt | rootfs   （TrustCache 是目标级固定组件）
role   : base | transform | overlay | stream | finalize
  - base      : 提供某层的起始二进制（kc 的起始内核、dt 的起始设备树）。每层选且仅选一个。
  - transform : 在起始二进制上原地叠加的变换（kc 的 pmu/mt/chestnut…、dt 的功能补充）。顺序由 requires/after 决定。
  - stream    : rootfs 基底流式写入（唯一）。
  - overlay   : rootfs 的文件集 overlay（health/ui/蓝牙…），各自独立部署。
  - finalize  : rootfs 收尾（var→DataB、SEP 固件、keybags、改 role）。
feature: core/touch/audio/wifi/baseband/sep/ui/bluetooth/health… 选挂的单位。
scope  : device（跨 iOS 版本复用）| version（随 iOS 版本变）。

apply() 签名随 role：
  base      : apply(ctx) -> 产出二进制路径
  transform : apply(ctx, art) -> 新二进制路径（art 为当前层产物）
  stream/overlay/finalize : apply(ctx) -> None（经 ctx.ssh 直接作用于设备）
"""
import ast
import hashlib
import importlib
import os
import re
import sys
from pathlib import Path

from . import log

LAYER_ORDER = ["ibss", "ibec", "dt", "kc", "rootfs"]
ROLE_ORDER = {"base": 0, "transform": 1, "stream": 2, "overlay": 3, "finalize": 4}
_DEFINED = []       # 已加载文件里定义的全部补丁
_REGISTRY = []      # 当前目标用到的


class Patch:
    id = None
    layer = None
    feature = "core"
    scope = "version"
    role = "transform"
    requires = ()
    after = ()       # Order only: absent patches are not selected.
    last = False     # 排在同角色最后（等并行构建产物的补丁，尽量晚跑）
    donors = ()
    note = ""
    versions = ()    # 共享补丁限定的系统版本（如 ("ios13", "ios14")）；空表示不限
    # 本补丁读的配置开关 {ctx.t 的键: 清单没写时的默认值}。声明了的键才能由系统记录覆盖
    # （slots set --setting，见 declared_settings / core/target.apply_settings）；rootfs 补丁的断点
    # 与 TrustCache 的指纹都带上这些键的当前值，开关一变就重做（见 setting_values）
    settings = {}
    switch = None    # settings 里的一个键：它关着时不选这个补丁（只用于内核等启动链补丁，键名以 kernel_ 开头）

    def __init_subclass__(cls, **kw):
        super().__init_subclass__(**kw)
        if "id" in vars(cls):
            _DEFINED.append(cls)

    def apply(self, ctx, art=None):
        raise NotImplementedError(f"{self.id} 未实现 apply")

    def prepare(self, ctx):
        """提前准备需要 DFU 的构建输入。"""
        pass

    def ahead(self, ctx):
        """kc：构建一开始就调，早于前面各步，能提前在后台算的先开工。"""

    def fetch(self, ctx):
        """init 时联网下好 apply 要用的包，免得写到一半才发现下不到。"""
        pass

    def replaces(self, ctx):
        """rootfs 的 overlay/finalize：系统卷上（相对卷根）本 patch 会整文件替换或删除的路径。
        写系统（stream）时跳过它们，大文件不必先写原版再覆盖。rootfs 与 patch-rootfs 的补丁选择必须一致：
        改了 feature 导致声明它的 patch 不再选中时，要重跑 rootfs。"""
        return ()

    # 下面三样由通用步骤（patches/shared/rootfs 的 trustcache、dyld_cache、launchd_cache）从选中的步骤里收齐，各做一次
    def signing_inputs(self, ctx):
        """要进 TrustCache 的：{"paths": [换进系统卷的程序], "detached": [(文件, 分离签名)], "entries": [(cdhash, 哈希类型)]}"""
        return {}

    def cache_edits(self, ctx, cache):
        """共享缓存的改动 [(地址, 原字节, 新字节)]，地址按 cache（iPad mini 4 同版本的 CacheIndex）写。"""
        return ()

    def located_edits(self, ctx, cache):
        """同上，但 cache 是目标自己的缓存，不再换算：给换算不过去的（如选择子，各机型缓存里次序不同）用。13～15 才有区别。"""
        return ()

    def launchd_edit(self, ctx, cache):
        """原地修改 launchd 的任务缓存（plist 字典）。"""

    def __repr__(self):
        return f"<{self.id} {self.layer}/{self.role} feat={self.feature}>"


PATCHES = Path(__file__).resolve().parent.parent / "patches"


def groups(target):
    """目标用到的补丁组（patches/ 下的目录），从通用到专门：通用 → 越狱 → 越狱在本系统 → 苹果 bug → 系统 → 芯片 → 芯片在本系统。"""
    system, soc = target.get("version", "ios13"), target["device"]["soc"]
    jailbreaks = [f"jailbreak/{path.name}" for path in sorted((PATCHES / "jailbreak").iterdir()) if path.is_dir() and path.name != "common"]
    names = ["shared", *(name for each in jailbreaks for name in (each, f"{each}/{system}")), "apple_bugs", f"system/{system}", f"device/{soc}", f"device/{soc}/{system}"]
    return [name for name in names if (PATCHES / name).is_dir()]


def discover(target):
    """加载目标用到的补丁组（见 groups），步骤是 patches/<组>/<层>/<步骤>.py；文件多的步骤是目录，主文件和目录同名（agx/agx.py）。
    只登记文件里自己写了 id 的补丁类：同目录没写 id 的是辅助代码，不加载；从别处 import 来的不算，复用时继承它再写一遍 id。"""
    _REGISTRY.clear()
    version = target.get("version", "ios13")
    for group in groups(target):
        for layer in LAYER_ORDER:
            directory = PATCHES / group / layer
            for path in sorted([*directory.glob("*.py"), *(path for path in directory.glob("*/*.py") if path.stem == path.parent.name)]):
                if not re.search(r"^\s+id ?= ?", path.read_text(encoding="utf-8"), re.M):
                    continue
                name = ".".join(path.relative_to(PATCHES.parent).with_suffix("").parts)
                importlib.import_module(name)
                _REGISTRY.extend(cls for cls in _DEFINED if cls.__module__ == name)
    _REGISTRY[:] = [cls for cls in _REGISTRY if not cls.versions or version in cls.versions]
    # 同名补丁 id 以后加载的组为准：按加载顺序（groups 的次序）去重后再排序，
    # 不能靠排序后 _instances 里“最后一个”（那取决于文件名，和组的先后无关）
    latest = {cls.id: cls for cls in _REGISTRY}
    _REGISTRY[:] = [cls for cls in _REGISTRY if latest[cls.id] is cls]
    _REGISTRY.sort(key=lambda cls: (cls.layer, cls.__module__.rsplit(".", 1)[-1]))
    return list(_REGISTRY)


def _tool_sources(path):
    """代码里写的仓库内路径对应的源码：文件本身，目录就是里面的全部文件（测试和隐藏文件除外）。"""
    if path.is_file():
        return [path]
    return [f for f in path.rglob("*") if f.is_file()
            and not any(part == "test" or part.startswith(".") for part in f.relative_to(path).parts)]


def code_digest(patch, tools=True):
    """补丁自己的代码、它引用的 patches/ 里的代码、同目录和子目录的资源（.S、.c 等，连同它们 #include 的）和代码里写明路径的源码（patches/…、tools/…）的指纹：改了就要重跑。
    patches/lib 的 Python 是通用库、tools/bin 是下载的工具，不算；patches/lib 里的源码写明了路径才算。tools=False：以前不算 tools/ 时的指纹，用来认旧断点。"""
    root, seen, todo = Path(__file__).resolve().parent.parent, {}, [Path(sys.modules[type(patch).__module__].__file__).resolve()]
    while todo:
        path = todo.pop().resolve()
        name = str(path.relative_to(root))
        if name in seen or not name.startswith(("patches/", "tools/")) or name.startswith("tools/bin/") \
                or name.startswith("patches/lib/") and path.suffix == ".py":
            continue
        seen[name] = path.read_bytes()
        if path.suffix in (".S", ".c", ".m", ".h"):
            todo += [f for f in (path.parent / m.decode() for m in re.findall(rb'^\s*#\s*include\s+"([^"]+)"', seen[name], re.M)) if f.is_file()]
        for node in ast.walk(ast.parse(seen[name])) if path.suffix == ".py" and name.startswith("patches/") else ():
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module, *(f"{node.module}.{a.name}" for a in node.names)]
            else:
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    if re.fullmatch(r"(\w[\w-]*/)*[\w.-]+\.\w+", node.value):
                        todo += [f for f in [path.parent / node.value] if f.is_file()]
                    if tools and re.fullmatch(r"(tools/(?!bin/)|patches/)[\w./-]+", node.value):
                        todo += _tool_sources(root / node.value)
                continue
            todo += [f for n in names for f in [root / (n.replace(".", "/") + ".py")] if f.is_file()]
    return hashlib.sha256(repr(sorted(seen.items())).encode()).hexdigest()[:16]


def setting_values(patch, target):
    """补丁声明的开关在目标里的当前值（清单或系统记录覆盖后的值；都没写取声明的默认值）。"""
    return {key: target.get(key, default) for key, default in sorted(patch.settings.items())}


def switched_off(patch, target):
    """补丁由开关控制，而且开关关着。"""
    return bool(patch.switch) and not target.get(patch.switch, patch.settings[patch.switch])


def declared_settings(target):
    """目标用到的补丁组里所有补丁声明的开关：{键: (默认值, 声明它的补丁 id 列表)}。默认值是清单里的值
    （ports 写了的），没写取补丁声明的默认值。不选补丁、不因 feature 未知而退出，只读注册表。"""
    found = {}
    for cls in discover(target):
        for key, default in cls.settings.items():
            value, owners = found.get(key, (target.get(key, default), []))
            found[key] = (value, owners + [cls.id])
    return found


def _instances():
    return {c.id: c() for c in _REGISTRY}


def _topo(patches):
    """按 requires 和可选 after 做稳定拓扑排序（同层内）。"""
    by_id = {p.id: p for p in patches}
    out, seen, temp = [], set(), set()

    def visit(p):
        if p.id in seen:
            return
        if p.id in temp:
            log.die(f"patch 依赖成环: {p.id}")
        temp.add(p.id)
        for dep in (*p.requires, *p.after):
            if dep in by_id:
                visit(by_id[dep])
        temp.discard(p.id)
        seen.add(p.id)
        out.append(p)

    for p in patches:
        visit(p)
    return out


def files_under(root):
    """目录里的全部文件与符号链接（相对 root），供覆盖层整目录写入的 patch 声明 replaces。"""
    root = str(root)
    paths = set()
    for here, dirs, files in os.walk(root):
        rel = os.path.relpath(here, root)
        for name in files + [d for d in dirs if os.path.islink(os.path.join(here, d))]:
            paths.add(name if rel == "." else f"{rel}/{name}")
    return paths


def stream_skip(ctx, prefix=""):
    """写系统时要跳过的路径（flow 在跑 stream 前收集），换算成相对 prefix 的路径。"""
    prefix = prefix.strip("/")
    paths = getattr(ctx, "stream_skip", None) or set()
    if not prefix:
        return set(paths)
    return {p[len(prefix) + 1:] for p in paths if p.startswith(prefix + "/")}


def _steps(target, ids, inst):
    """补丁名换成它的步骤（patches/groups.py）；步骤名原样。"""
    from patches.groups import table
    groups, out = table(target), set()
    for pid in ids:
        out.update([pid] if pid in inst or pid not in groups else [s for s in groups[pid][1] if s in inst])
    return out


def select(target):
    """按目标清单挑选 patch，返回 {layer: [有序 patch 实例]}。

    选中规则：patch.feature ∈ target['features'] 或 patch.id ∈ target.get('patches')，
    kc_patches 可覆盖 KC transform 选择；exclude 排除补丁；bases 指定各层基底。
    """
    discover(target)
    inst = _instances()
    features = set(target.get("features", []))
    want_ids = _steps(target, target.get("patches", []), inst)
    kc_picks = target.get("kc_patches")
    if kc_picks is not None:
        kc_picks = _steps(target, kc_picks, inst)
    if kc_picks is not None:
        want_ids.update(kc_picks)
    exclude = _steps(target, target.get("exclude", []), inst) | {p.id for p in inst.values() if switched_off(p, target)}
    bases = target.get("bases", {})

    unknown = (want_ids | exclude) - inst.keys()
    if unknown:
        log.die(f"未知 patch: {', '.join(sorted(unknown))}")
    if kc_picks is not None:
        invalid = [pid for pid in kc_picks if inst[pid].layer != "kc" or inst[pid].role == "base"]
        if invalid:
            log.die(f"--patches 请选择 KC transform: {', '.join(invalid)}")
    known_features = {p.feature for p in inst.values()}
    unknown_features = features - known_features
    if unknown_features:
        log.die(f"未知 feature: {', '.join(sorted(unknown_features))}")

    chosen = []
    for p in inst.values():
        if p.id in exclude:
            continue
        if p.role == "base":
            if bases.get(p.layer) == p.id:
                chosen.append(p)
            continue
        if p.layer == "kc" and kc_picks is not None:
            if p.id in kc_picks:
                chosen.append(p)
        elif p.feature in features or p.id in want_ids:
            chosen.append(p)

    # A selected transform brings its prerequisites with it. Explicit excludes
    # and a different base are configuration errors rather than partial builds.
    selected = {p.id for p in chosen}
    pending = list(chosen)
    while pending:
        patch = pending.pop()
        for dep in patch.requires:
            if dep in selected:
                continue
            if dep in exclude or dep not in inst:
                log.die(f"{patch.id} 需要 {dep}，请调整 patches/exclude")
            required = inst[dep]
            if required.role == "base" and bases.get(required.layer) != dep:
                log.die(f"{patch.id} 需要基底 {dep}")
            selected.add(dep)
            chosen.append(required)
            pending.append(required)

    # 校验每层 base 唯一
    result = {}
    for layer in LAYER_ORDER:
        group = [p for p in chosen if p.layer == layer]
        bases_in = [p for p in group if p.role == "base"]
        if layer in ("dt", "kc") and len(bases_in) != 1:
            names = [b.id for b in bases_in]
            log.die(f"{layer} 层需要且仅需要一个 base（当前: {names or '无'}；"
                    f"在清单 bases['{layer}'] 指定）")
        group.sort(key=lambda p: (ROLE_ORDER.get(p.role, 9),))
        group = _topo(group)
        group.sort(key=lambda p: (ROLE_ORDER.get(p.role, 9), p.last))
        result[layer] = group
    return result


def grouped(selection, target):
    """选中的步骤收成补丁：[(层, 补丁名, 说明, [步骤])]，按第一个步骤的位置排。"""
    from patches.groups import table
    groups = table(target)
    owner = {step: name for name, (_, steps) in groups.items() for step in steps}
    out = {}
    for layer in LAYER_ORDER:
        for p in selection.get(layer, []):
            name = owner.get(p.id, p.id)
            out.setdefault(name, (layer, name, groups[name][0] if name in groups else p.note, []))[3].append(p)
    return list(out.values())


def summary(selection, target):
    lines = []
    for layer, name, note, steps in grouped(selection, target):
        features = "+".join(dict.fromkeys(p.feature for p in steps))
        lines.append(f"  [{layer:6s}] {features:17s} {name:20s} {note}")
        if [p.id for p in steps] != [name]:
            lines.append(f"{'':29s}{' '.join(p.id.split('.', 1)[1] for p in steps)}")
    return "\n".join(lines)
