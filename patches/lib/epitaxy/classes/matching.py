"""两份内核的函数配对（pairs.json、match.json、all.json、data.json）。只看两份内核和下面 FACTS 这几项配置，和搬什么、怎么搬无关，
所以按内容存一处（ipsw/cache/derived/match/<指纹>/，见 pool.py）几份配置共用，完整配置还在等版本差异表时就能先开工：

    found = matching.ahead(K12_PATH=…, K13_PATH=…, …)      # 后台先算着，算过就什么也不做
    found()                                                   # 要用了：等它算完，返回目录

算的那个进程，移植配置就是本模块。
"""
import ast
import json
import os
from pathlib import Path

from core import firmware
from patches.lib.epitaxy.classes import pool, sources

FACTS = dict(K12_PATH=None, K13_PATH=None, VIRTUAL={}, REPLACED=frozenset(), SPLIT_OLD=False, SAME_AS={})
FILES = ("pairs.json", "match.json", "all.json", "data.json")


def ahead(**facts):
    """后台算着，返回一个函数：要用时调它，等算完，给出放结果的目录。"""
    facts = {**FACTS, **facts}
    facts.update((k, firmware.get(v)) for k, v in facts.items() if isinstance(v, str))
    plain = {k: str(v) if isinstance(v, Path) else set(v) or () if isinstance(v, frozenset) else v for k, v in facts.items()}
    return pool.begin(__name__, pool.DERIVED / "match" / sources.stamp(sources.engine("harvest", "vharvest"), facts)[:20],
                      {"REFRACT_PORT": __name__, "REFRACT_MATCH": repr(plain)})


def _main():
    from patches.lib.epitaxy.classes import harvest, vharvest
    from patches.lib.epitaxy.classes.images import K12, K13
    from patches.lib.parallel import Task

    def pairs():
        harvest.main([])
        vharvest.main([])
    task = Task()                                                       # 两部分互不依赖：子进程收函数对应，本进程做全内核匹配
    process = task.start(pairs)
    matched = harvest.match_all(K12(), K13())
    task.result()
    process.join()
    harvest.match(K12(), K13(), {int(a, 16) for a in json.loads(harvest.OUT.read_text())}, matched)


if "REFRACT_MATCH" in os.environ:                                       # 当配置用
    _facts = ast.literal_eval(os.environ["REFRACT_MATCH"])
    NAME = pool.name()
    globals().update(_facts, K12_PATH=Path(_facts["K12_PATH"]), K13_PATH=Path(_facts["K13_PATH"]), REPLACED=frozenset(_facts["REPLACED"]))
if __name__ == "__main__":
    pool.fill(_main)
