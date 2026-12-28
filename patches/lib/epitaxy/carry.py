"""把旧版内核补丁里写死的地址搬到新版内核：每个地址给出新地址和依据，搬不动的说明原因。

    python3 -m patches.lib.epitaxy.carry 旧内核.raw 新内核.raw 补丁.py ...

代码地址先靠 match 找到对应函数，再按指令骨架对齐到函数内的同一条指令；数据地址用 match 的数据对应。
“原样”= 那条指令除地址和偏移外完全相同，可以直接换地址；“需看”= 指令变了，补丁内容也要跟着改。
对应结果按两个内核的内容缓存在 ipsw/cache/derived/epitaxy/。
"""
import bisect
import hashlib
import json
import re
import sys
from collections import namedtuple
from pathlib import Path

from patches.lib.epitaxy import match, native
from patches.lib.parallel import put

CACHE = Path(__file__).resolve().parents[3] / "ipsw/cache/derived/epitaxy"
ADDRESS = re.compile(r"0xfffffff0[0-9a-fA-F]{8}\b")
NOP = 0xd503201f

Carried = namedtuple("Carried", "address state why")        # address 为 None 时 state 是 "没有"


class Carrier:
    def __init__(self, old, new, pairs, data):
        self.old, self.new, self.pairs, self.data = old, new, pairs, data
        self.starts = sorted(va for found in old.functions.values() for va in found)

    def __call__(self, va):
        if not self.old.owner(va):
            if va in self.data:
                return Carried(self.data[va], "原样", "数据对应")
            return Carried(None, "没有", "数据地址没有对应")
        start = self.starts[max(0, bisect.bisect_right(self.starts, va) - 1)]
        if not start <= va < self.old.end[start]:
            return Carried(None, "没有", "不在任何函数里")
        if start not in self.pairs:
            return Carried(None, "没有", f"所在函数 {start:#x} 没有对应")
        target = self.pairs[start]
        a, b = self._instructions(self.old, start), self._instructions(self.new, target)
        note = f"函数 {start:#x} → {target:#x}"
        if va == start:
            return Carried(target, "原样" if a[0][1] == b[0][1] else "需看", note)
        at = next((i for i, (pc, _) in enumerate(a) if pc >= va), None)
        for i, j, n in native.SequenceMatcher(None, [t for _, t in a], [t for _, t in b], autojunk=False).get_matching_blocks():
            if at is not None and i <= at < i + n:
                whole = "原样" if n >= 4 or n == len(a) else "需看"          # 孤零零一两条相同不算证据
                return Carried(b[j + at - i][0], whole, note)
        return Carried(None, "没有", note + "，那条指令变了")

    @staticmethod
    def _instructions(image, start):
        w = image.body(start)
        return list(zip([start + 4 * i for i, x in enumerate(w) if x != NOP], match.tokens(w).tolist()))


def carrier(old_path, new_path, progress=lambda text: None):
    from patches.lib.epitaxy.classes.images import K13, view
    digest = hashlib.sha1()
    for path in (old_path, new_path, match.__file__, native.SOURCE):
        digest.update(hashlib.sha1(Path(path).read_bytes()).digest())
    cache = CACHE / f"{digest.hexdigest()[:16]}.json"
    old, new = view(K13(Path(old_path))), view(K13(Path(new_path)))
    if not cache.exists():
        m = match.Matcher(old, new, progress=progress).run()
        cache.parent.mkdir(parents=True, exist_ok=True)
        put(cache, json.dumps(dict(pairs=list(m.pairs.items()), data=[(a, v[0]) for a, v in m.data().items()])))
    saved = json.loads(cache.read_text())
    return Carrier(old, new, dict(saved["pairs"]), dict(saved["data"]))


def main(argv):
    carry = carrier(argv[0], argv[1], progress=lambda text: print(text, file=sys.stderr))
    for path in map(Path, argv[2:]):
        rows = [(va, carry(va)) for va in sorted({int(x, 16) for x in ADDRESS.findall(path.read_text())})]
        if rows:
            print(f"{path.name}  原样 {sum(c.state == '原样' for _, c in rows)} / {len(rows)}")
        for va, c in rows:
            print(f"  {va:#x} → {c.address and hex(c.address)}  {c.state}  {c.why}")


if __name__ == "__main__":
    main(sys.argv[1:])
