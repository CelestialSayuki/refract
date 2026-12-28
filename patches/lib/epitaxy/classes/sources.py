"""派生数据的指纹：算它的源码（沿 import 找全）加上用到的配置取值。不读移植配置，配置模块自己也能用。"""
import hashlib
import re
from functools import lru_cache
from pathlib import Path

from patches.lib.epitaxy.classes.pool import ROOT

PACKAGE = "patches.lib.epitaxy.classes."
IMPORT = re.compile(r"^\s*from (patches[\w.]*) import (\([^)]*\)|.*)$", re.M)


@lru_cache(maxsize=None)
def content(path):
    return hashlib.sha1(path.read_bytes()).hexdigest()


def flat(x):
    """按取值写成文本，集合、字典的次序不影响结果；文件看内容，放在哪个工作副本里都一样。"""
    if isinstance(x, Path) and x.is_file():
        return content(x)
    if isinstance(x, dict):
        return "{%s}" % ",".join(sorted(f"{flat(k)}:{flat(v)}" for k, v in x.items()))
    if isinstance(x, (set, frozenset)):
        return "<%s>" % ",".join(sorted(map(flat, x)))
    if isinstance(x, (list, tuple)):
        return "(%s)" % ",".join(map(flat, x))
    return repr(vars(x)) if type(x).__repr__ is object.__repr__ and hasattr(x, "__dict__") else repr(x)


@lru_cache(maxsize=None)
def sources(*names, without=()):
    """从这几个模块出发，沿 import 找到的全部源码 {模块: 内容}：结果只可能受它们影响。without：引用了但和结果无关的模块。"""
    out, todo = {}, [PACKAGE + n for n in names]
    while todo:
        name = todo.pop()
        path = ROOT / (name.replace(".", "/") + ".py")
        if name in out or name.startswith(PACKAGE) and name[len(PACKAGE):] in without or not path.exists():
            continue
        out[name] = path.read_text()
        for package, what in IMPORT.findall(out[name]):
            todo += [package, *(f"{package}.{x.split()[0]}" for x in what.split("#")[0].strip("() \n").replace("\n", " ").split(",") if x.strip())]
    return dict(sorted(out.items()))


def stamp(text, facts):
    """源码和原始输入 text 加上配置取值 {名字: 值} 的指纹。"""
    return hashlib.sha1((text + "\n".join(f"{k}={flat(v)}" for k, v in sorted(facts.items()))).encode()).hexdigest()


def engine(*names, without=()):
    """这几个模块（连同它们引用的）的源码合起来。"""
    return "\n".join(sources(*names, without=without).values()) + "".join(map(content, sorted(Path(__file__).parents[1].glob("*.[ch]"))))
