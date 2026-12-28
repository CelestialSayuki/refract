"""相邻版本之间保留类的差异，只认类名和槽号、字段偏移，可以叠加：原机末代系统 → 任意版本。直接跨太多版推不准，拿中间版本的原版内核分段推。

    made(配置模块, 哪一段, 输入文件, …)      # 生成一段，存在 ipsw/cache/derived/steps/，源码和内核没变就用现成的
    load([第一段, 第二段, …])               # 叠成一段

一段里：slots {类: {map: [[旧槽起点, 新槽起点, 个数]], n12, n13}}，layout {类: [[旧起, 旧止, 位移或 null]]}（没盖到的偏移不动）。
"""
import fcntl
import hashlib
import json
import os
import subprocess
import sys
from functools import reduce
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
END = 1 << 40


def made(config, step, inputs, env, kin):
    """step 那一段差异表（JSON 文本，在锁里读：别的工作副本随时可能重算），缺了或 inputs（配置源码、两份内核）、引擎源码变了就另开进程算。kin：先跑一遍 siblings，让同源驱动给共有基类作证。"""
    out = ROOT / "ipsw/cache/derived/steps" / step / "steps.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    stamp = out.with_suffix(".stamp")
    engine = sorted(f for f in Path(__file__).parents[1].rglob("*") if f.suffix in (".py", ".c"))
    with open(out.with_suffix(".lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        digest = hashlib.sha1(b"".join(hashlib.sha1(Path(f).read_bytes()).digest() for f in (*engine, *inputs))).hexdigest()
        if out.exists() and stamp.exists() and stamp.read_text() == digest:
            return out.read_text()
        print(f"[*] 生成版本差异表 {step} …", flush=True)
        stamp.unlink(missing_ok=True)
        env = {**os.environ, "REFRACT_PORT": config, "REFRACT_STEP": step, "PYTHONDONTWRITEBYTECODE": "1", **env}
        run = lambda module, path: subprocess.run([sys.executable, "-m", f"{__package__}.{module}", str(path)], cwd=ROOT, env=env, check=True, stdout=subprocess.DEVNULL)
        if kin:
            run("siblings", found := out.with_name("siblings.json"))
            env["REFRACT_SIBLINGS"] = str(found)
        run("steps", out)
        stamp.write_text(digest)
        return out.read_text()


def dump(output):
    from patches.lib.epitaxy.classes import port, prepare, rewrite
    PORT = port.current()
    prepare.ensure()
    reg = rewrite.Context().reg
    out = dict(slots={}, layout={})
    for name, info in sorted(reg.info12.items()):
        if info["owner"] in PORT.REPLACED or reg.ported(name):
            continue
        found = reg.slot_map(name)
        if found:
            out["slots"][name] = dict(map=_runs({i: j for i, (j, _) in found[0].items()}), n12=found[1], n13=found[2])
        table = reg.layout(name)[0]
        if table and any(d != 0 for _, _, d, _ in table):
            out["layout"][name] = [[lo, hi, d] for lo, hi, d, _ in table]
    Path(output).write_text(json.dumps(out, separators=(",", ":"), sort_keys=True))


def _runs(mapping):
    """{旧槽: 新槽} 压成 [旧起点, 新起点, 连续个数]。"""
    out = []
    for i, j in sorted(mapping.items()):
        if out and out[-1][0] + out[-1][2] == i and out[-1][1] + out[-1][2] == j:
            out[-1][2] += 1
        else:
            out.append([i, j, 1])
    return out


def slot_map(step):
    return {a + k: b + k for a, b, n in step["map"] for k in range(n)}


def deleted(step):
    """这一段里删掉了的旧槽：没有对应，而且前后两个有对应的槽在新表里挨着，中间没有位置。"""
    mapping, out = slot_map(step), []
    keys = sorted(mapping)
    for lo, hi in zip(keys, keys[1:]):
        if hi - lo > 1 and mapping[hi] - mapping[lo] == 1:
            out += range(lo + 1, hi)
    return set(out)


def overlay(name, mapping, step, wrap=lambda j: j):
    """把叠好的差异盖到引擎自己推的映射上；别的槽若占了同一个新槽则撤掉。差异表没提到的槽（两段的引擎都没给过）仍用引擎推的。"""
    fixed = slot_map(step)
    taken = set(fixed.values())
    for i in [i for i, j in mapping.items() if i not in fixed and (j[0] if isinstance(j, tuple) else j) in taken]:
        del mapping[i]
    mapping.update({i: wrap(j) for i, j in fixed.items()})
    return mapping


def _ranges(table):
    """补齐没盖到的区间（位移 0），按起点排好。"""
    out, at = [], 0
    for lo, hi, d in sorted(table, key=lambda r: r[0]):
        if lo > at:
            out.append((at, lo, 0))
        if hi > max(lo, at):
            out.append((max(lo, at), hi, d))
            at = hi
    return out + ([(at, END, 0)] if at < END else [])


def _layout(first, second):
    out = []
    for lo, hi, d in _ranges(first):
        if d is None:
            out.append((lo, hi, None))
            continue
        for x, y, e in _ranges(second):
            a, b = max(lo + d, x), min(hi + d, y)
            if a < b:
                out.append((a - d, b - d, None if e is None else d + e))
    merged = []
    for lo, hi, d in sorted(out, key=lambda r: r[0]):
        if merged and merged[-1][1] == lo and merged[-1][2] == d:
            merged[-1][1] = hi
        else:
            merged.append([lo, hi, d])
    return merged if any(d != 0 for _, _, d in merged) else []          # 位移 0 的也要留着：引擎把没盖到的偏移当成不知道


def compose(a, b):
    """a（甲→乙）接 b（乙→丙）得甲→丙。只在一段里有的类按另一段不变处理；乙里有、丙里没有的槽是删掉了的虚函数。"""
    slots = {}                                     # 只在乙→丙里有的类：不知道甲的槽号，留给引擎自己推
    for name, first in a["slots"].items():
        second = b["slots"].get(name)
        if not second:
            slots[name] = first
            continue
        after = slot_map(second)
        slots[name] = dict(map=_runs({i: after[j] for i, j in slot_map(first).items() if j in after}), n12=first["n12"], n13=second["n13"])
    layout = {name: table for name in {*a["layout"], *b["layout"]} if (table := _layout(a["layout"].get(name, []), b["layout"].get(name, [])))}
    gone = {}
    for name, first in a["slots"].items():
        second = b["slots"].get(name)
        there = deleted(second) if second else set()
        rows = deleted(first) | set(a.get("gone", {}).get(name, ())) | {i for i, j in slot_map(first).items() if j in there}
        if rows:
            gone[name] = sorted(rows)
    return dict(slots=slots, layout=layout, gone=gone)


def load(parts):
    return reduce(compose, map(json.loads, parts))


if __name__ == "__main__":
    dump(sys.argv[1])
