"""12→13 的外部地址对应。

同一个 kext 在 12.5.8 和 13.7 里按源码顺序调用外部函数，调用序列大体平行。做法：
1. 种子：两边的外部目标按函数指纹（calls.fingerprint）配对，唯一命中的当锚点。
2. 对每个共有 kext，把 12 的调用序列用已知对应翻成 13 的地址，与 13 的调用序列做序列对齐（difflib），
   锚点之间长度相等的空隙逐位配对，记一票。
3. 票数够、且没有冲突的对应并入锚点，重复几轮。
结果是 {12 地址: [13 地址, 来源, 骨架相似度]}，来源是 fp（指纹，相似度 1）或 vote（序列对齐，相似度 ≥ 0.5 才收）。
另有 match.json：epitaxy.match 做全内核函数匹配，只取 A7 独有 kext 调到、上面又没结论的外部函数，格式与 maps/*.json 相同，
由 maps.known 垫在人工条目下面。只经指针（虚表、回调表）用到的标 pointer。
"""
import json
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

from patches.lib.epitaxy.classes import port
from patches.lib.epitaxy.classes.calls import externals, fingerprint, words
from patches.lib.epitaxy.classes.images import K12, K13, view
from patches.lib.epitaxy.match import Matcher
from patches.lib.epitaxy.native import SequenceMatcher, matching_blocks

OUT = port.current().derived / "pairs.json"
SAME_AS = port.current().SAME_AS
MATCH = OUT.with_name("match.json")
DATA = OUT.with_name("data.json")                        # 配上的函数里同一位置取的数据地址
ALL = OUT.with_name("all.json")                          # 全内核匹配配出的全部函数对


def _fp_table(read, addresses):
    table = defaultdict(list)
    for address in addresses:
        raw = read(address)
        jump = raw and int.from_bytes(raw[:4], "little") >> 26 == 5                 # 整个函数就一条 b：彼此都一样，指纹认不出是哪个
        fp = fingerprint(raw, 0) if raw and not jump else None
        if fp:
            table[fp].append(address)
    return table


def collect(k12, k13, bundles=None):
    """共有 kext 的外部调用序列：{bundle: (seq12, seq13)}，序列元素是目标地址。"""
    out = {}
    for bundle in k12.kexts:
        if bundle not in k13.kexts or (bundles and bundle not in bundles):
            continue
        c12, c13 = k12.code(bundle), k13.code(bundle)
        if c12 and c13:
            out[bundle] = ([t for _, t, _ in externals(c12)],
                           [t for _, t, _ in externals(c13, k13.stub_target)])
    return out


def seeds(k12, k13, sequences):
    t12 = {t for a, _ in sequences.values() for t in a}
    t13 = {t for _, b in sequences.values() for t in b}

    def reader(kernel):
        def read(address):
            try:
                return kernel.kernel.read(address, 2048)
            except Exception:
                return None
        return read
    a, b = _fp_table(reader(k12), t12), _fp_table(reader(k13), t13)
    return {x[0]: y[0] for fp, x in a.items() if len(x) == 1 and len(b.get(fp, ())) == 1 for y in [b[fp]]}


def _body(kernel, address):
    """函数体骨架（同 fingerprint 的抹法），到第一个 ret 或 256 字。"""
    memo = kernel.kernel.__dict__.setdefault("_bodies", {})
    if address not in memo:
        try:
            w = words(kernel.kernel.read(address, 1024))[:256].astype(np.uint32)
        except Exception:
            w = np.empty(0, np.uint32)
        jump, page = (w & 0x7c000000) == 0x14000000, (w & 0x9f000000) == 0x90000000
        w[jump] &= np.uint32(0xfc000000)
        w[page] &= np.uint32(0x9f00001f)
        end = np.nonzero(w == 0xD65F03C0)[0]
        memo[address] = w[:end[0] + 1].copy() if len(end) else w
    return memo[address]


def similarity(k12, k13, a, b):
    """两个函数骨架的相似度 0..1（difflib）。"""
    x, y = _body(k12, a), _body(k13, b)
    total = len(x) + len(y)
    return 2.0 * sum(n for _, _, n in matching_blocks(x, y)) / total if total else 1.0


def align(sequences, known, k12=None, k13=None, rounds=4, min_votes=2, min_sim=0.5):
    pairs = dict(known)
    sources = {a: "fp" for a in known}
    taken, aligned = set(pairs.values()), {}
    for _ in range(rounds):
        votes = defaultdict(Counter)
        for bundle, (s12, s13) in sequences.items():
            mapped = [pairs.get(t, ("?", t)) for t in s12]
            if aligned.get(bundle, (None,))[0] != mapped:                       # 上一轮没给它添新的对应，对齐结果就不变
                aligned[bundle] = mapped, SequenceMatcher(None, mapped, s13, autojunk=False).get_opcodes()
            for tag, i1, i2, j1, j2 in aligned[bundle][1]:
                if tag == "equal":
                    continue
                if tag == "replace" and i2 - i1 == j2 - j1:
                    for x, y in zip(s12[i1:i2], s13[j1:j2]):
                        if x not in pairs and y not in taken:
                            votes[x][y] += 1
        added = 0
        for x, counter in votes.items():
            (y, n), *rest = counter.most_common(2)
            if n >= min_votes and (not rest or rest[0][1] * 2 <= n):
                # 高票且一边倒的不看骨架相似度（noreturn 等差异会把相似度压得很低，如 panic 只有 0.09）
                strong = n >= 6 and (not rest or rest[0][1] * 5 <= n)
                if k12 is not None and not strong and similarity(k12, k13, x, y) < min_sim:
                    continue
                pairs[x] = y
                taken.add(y)
                sources[x] = "vote"
                added += 1
        if not added:
            break
    return pairs, sources, votes


def main(argv):
    k12, k13 = K12(), K13()
    sequences = collect(k12, k13)
    known = seeds(k12, k13, sequences)
    print(f"共有 kext {len(sequences)} 个，指纹种子 {len(known)} 个", flush=True)
    pairs, sources, votes = align(sequences, known, k12, k13)
    out = Path(argv[0]) if argv else OUT
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({hex(a): [hex(b), sources[a], round(similarity(k12, k13, a, b), 2)]
                               for a, b in sorted(pairs.items())}, indent=0))
    print(f"对应 {len(pairs)} 个（fp {sum(1 for s in sources.values() if s == 'fp')}），写到 {out}")


def _referenced(image, bundles):
    """这些 kext 取地址或经函数指针表（虚表、回调表）用到的、别人的函数。"""
    store = image.features
    target, kind, row = store.uses
    starts = store.starts.tolist()
    addresses = {t for t, r in zip(target[kind == 2].tolist(), row[kind == 2].tolist()) if image.owner(starts[r]) in bundles}
    used = addresses.union(*(image.table(va).tolist() for va in addresses if image.is_table(va)))
    return {va for va in used if va in image.end and image.owner(va) not in bundles}


def match_all(k12, k13):
    matched = Matcher(view(k12, SAME_AS), view(k13), progress=lambda text: print("匹配：" + text, flush=True)).run()
    ALL.write_text(json.dumps(matched.pairs))
    DATA.write_text(json.dumps({p: found[0] for p, found in matched.data().items()}))
    return matched


def match(k12, k13, known, matched=None):
    from patches.lib.epitaxy.classes.inventory import missing_kexts
    matched = matched or match_all(k12, k13)
    missing = missing_kexts(k12, k13)
    called = {target for bundle in missing for _, target, _ in externals(k12.code(bundle))}
    wanted = sorted((called | _referenced(matched.old, {SAME_AS.get(b, b) for b in missing})) - known)
    names = k13.names()
    table = {hex(a): {"to": hex(matched.pairs[a]), "name": names.get(matched.pairs[a], ""), "source": "match", "evidence": matched.evidence[a],
                      "owner": matched.old.owner(a), **({} if a in called else {"pointer": True})}
             for a in wanted if a in matched.pairs and (a in called or matched.old.body(a).size >= 3)      # 经指针用到的空桩彼此一样，分不清是哪个
             and (matched.evidence[a].startswith(("字符串", "夹住")) or matched.score(a, matched.pairs[a]) >= 0.5)}      # 字符串唯一相同、位置夹死本身就够硬
    MATCH.write_text(json.dumps(table, indent=0, ensure_ascii=False))
    print(f"全内核匹配：要找 {len(wanted)} 个外部函数，给出 {len(table)} 个，写到 {MATCH}")
