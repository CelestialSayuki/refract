"""A7 缺的 kext 的外部依赖清单与对应进度。

对每个 12.5.8 独有的 kext：外部调用目标按"落在哪里"分组（内核 / 某个共有 kext / 另一个 A7 独有 kext），
每个目标带调用次数、是否已有 12→13 对应（pairs.json）。
"""


def owner_table(k12):
    """12 的代码地址 → 所属 kext 名；内核本体返回 'kernel'。"""
    ranges = sorted((s.code, s.end, b) for b, e in k12.kexts.items()
                    for s in [k12.stub(b)] if s and s.size)
    return ranges


def owner(ranges, address):
    for lo, hi, bundle in ranges:
        if lo <= address < hi:
            return bundle
    return "kernel"


def missing_kexts(k12, k13):
    return sorted((b for b in k12.kexts if b not in k13.kexts and k12.code(b)),
                  key=lambda b: k12.stub(b).index)
