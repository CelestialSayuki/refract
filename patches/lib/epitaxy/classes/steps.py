"""两版内核之间保留类的差异，只认类名和槽号、字段偏移：原机末代系统 → 目标版本。现扫两份内核，扫不准的由配置模块给规则。

    wait = begin(配置模块, 名字, 输入文件, …)      # 后台推，按源码和内核的内容存在 ipsw/cache/derived/steps/，没变就用现成的
    load(wait())                                       # 要用了

内容：slots {类: {map: [[旧槽起点, 新槽起点, 个数]], n12, n13}}，layout {类: [[旧起, 旧止, 位移或 null]]}（没盖到的偏移不动）。
"""
import hashlib
import json
import os
from pathlib import Path

from patches.lib.epitaxy.classes import pool

def begin(config, step, inputs, env, kin):
    """后台算 step 那一段差异表，返回取它的函数（给出 JSON 文本）。inputs：配置源码、两份内核。kin：先跑一遍 siblings，让同源驱动给共有基类作证。"""
    engine = sorted(f for f in Path(__file__).parents[1].rglob("*") if f.suffix in (".py", ".c", ".h"))
    digest = hashlib.sha1(b"".join(hashlib.sha1(Path(f).read_bytes()).digest() for f in (*engine, *inputs))).hexdigest()
    out = pool.DERIVED / "steps" / f"{step}-{digest[:12]}"
    if not (out / "done").exists():
        print(f"[*] 生成版本差异表 {step} …", flush=True)
    wait = pool.begin(__name__, out, {"REFRACT_PORT": config, "REFRACT_STEP": step, "REFRACT_KIN": "1" if kin else "", **env})
    return lambda: (wait() / "steps.json").read_text()


def _main():
    from patches.lib.epitaxy.classes import port, prepare, rewrite, siblings
    PORT = port.current()
    if os.environ["REFRACT_KIN"]:
        prepare.ensure(only=())
        siblings.dump(found := pool.folder() / "siblings.json")
        os.environ["REFRACT_SIBLINGS"] = str(found)
        port.reload()                                                   # 作证的结果进了配置，内核和类不用重读
    prepare.ensure(only=("layouts.json",))
    reg = rewrite.shared().reg
    out = dict(slots={}, layout={})
    for name, info in sorted(reg.info12.items()):
        if info["owner"] in PORT.REPLACED or reg.ported(name):
            continue
        found = reg.slot_map(name)
        if found:
            out["slots"][name] = dict(map=_runs({i: j for i, (j, _) in found[0].items()}), n12=found[1], n13=found[2])
        table = reg.layout(name)[0]
        if table and (any(d != 0 for _, _, d, _ in table) or reg.size12(name) != reg.size13(name)):          # 大小变了、字段没动的也要写明
            out["layout"][name] = [[lo, hi, d] for lo, hi, d, _ in table]
    out["gone"] = {name: sorted(rows) for name, step in out["slots"].items() if (rows := (deleted(step) | PORT.GONE_SLOTS.get(name, set())) - set(slot_map(step)))}
    (pool.folder() / "steps.json").write_text(json.dumps(out, separators=(",", ":"), sort_keys=True))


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
    """把差异盖到引擎自己推的映射上；别的槽若占了同一个新槽则撤掉。差异表没提到的槽仍用引擎推的。"""
    fixed = slot_map(step)
    taken = set(fixed.values())
    for i in [i for i, j in mapping.items() if i not in fixed and (j[0] if isinstance(j, tuple) else j) in taken]:
        del mapping[i]
    mapping.update({i: wrap(j) for i, j in fixed.items()})
    return mapping


def load(text):
    return json.loads(text)


if __name__ == "__main__":
    pool.fill(_main)
