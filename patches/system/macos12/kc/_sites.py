"""内核补丁的地址。

各补丁里和 kc_sites.py、xnu_sites.py 里的地址都按 iPad Air 2 的内核（kernelcache.release.ipad5b，15.8.8 19H422）写。
别的机型的同版本内核（iPad mini 4 是 ipad5）构建时换算，见 patches/lib/kernel/same_build.py；清单里用
kernel_reference、kernel_moved 说明。Air 2 自己不换算。
"""
import importlib
from types import SimpleNamespace

from patches.lib.kernel.same_build import locator


def at(ctx, value):
    """value 里的内核地址换成这个目标的；可以是一个地址，也可以是嵌套的表。"""
    return locator(ctx.t).translate(value)


def load(ctx, name):
    return at(ctx, getattr(importlib.import_module(ctx.t["kc_sites"]), name))


def module(ctx, key):
    """清单 key 指的整个地址表模块，大写的各项都换算好。"""
    source = importlib.import_module(ctx.t[key])
    return SimpleNamespace(**{k: at(ctx, v) for k, v in vars(source).items() if k.isupper()})
