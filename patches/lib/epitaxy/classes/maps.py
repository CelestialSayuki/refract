"""旧内核地址 → 新内核地址的对应表。

自动部分在 ipsw/cache/derived/<配置名>/：pairs.json 是逐个配对的，match.json 是全内核匹配的（harvest.py 生成，可重建，不入库）。
匹配器给不出或给错的写在移植配置的 MANUAL 里（整数键）。
"""
import json
from pathlib import Path

from patches.lib.epitaxy.classes import port
from patches.lib.epitaxy.classes.harvest import MATCH, OUT
from patches.lib.epitaxy.classes.inventory import owner

PORT = port.current()


def load_auto():
    return {int(k, 16): int(v[0], 16) for k, v in json.loads(Path(OUT).read_text()).items()} if Path(OUT).exists() else {}


def known():
    """全内核匹配给出的外部函数（除了接空函数的那些），再盖上人工核对过的。"""
    table = json.loads(MATCH.read_text()) if MATCH.exists() else {}
    out = {int(k, 16): int(v["to"], 16) for k, v in table.items() if int(k, 16) not in PORT.NOOP_ADDRESSES and v.get("owner") not in PORT.NOOP_OWNERS}
    return out | {a: to for a, to in PORT.MANUAL.items() if isinstance(a, int)}                     # 按 bundle 登记的是类型
