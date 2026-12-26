"""从 12 的字节自动推出 合成 kext 需要的 spec。

derive(bundle) 返回 dict：
  classes     每个类 vtable/slots、meta（vtable/slots + OSMetaClass 基类 12/13 起点与槽数）、meta_object、base、name、size
              base 为 {"of": 下标}（本 kext 内更靠前的类，已按父在前排序）或 {"external": 类名, "meta": 元类对象}，后者由 family_spec 落到具体虚表
  init/term   __kmod_init/__kmod_term 里落在本 kext 代码内的函数（顺序即执行顺序）
  kmod_*      kmod_info 的名字（bundle id）、版本、start/stop
  unresolved  没法自动定的事实清单（人工补）
"""
import struct

from patches.lib.epitaxy.classes import classes as classes_mod
from patches.lib.epitaxy.classes.images import K12, K13
from patches.lib.kernel.merged_kc import va_of

def _section(kernel, name):
    return next(x for s in kernel.segs for x in s["sections"] if x["name"] == name)


def _pointers(kernel, name):
    sec = _section(kernel, name)
    raw = kernel.read(sec["addr"], sec["size"])
    return [va_of(v) for v in struct.unpack(f"<{len(raw) // 8}Q", raw)]


def _order(cls):
    """父在前的拓扑序，返回 (新列表, 旧下标→新下标)。"""
    new, placed = [], {}
    remaining = list(range(len(cls)))
    while remaining:
        for i in remaining:
            base = cls[i]["base"]
            if "of" not in base or base["of"] in placed:
                placed[i] = len(new)
                new.append(i)
                remaining.remove(i)
                break
        else:
            raise ValueError("类继承成环")
    return [cls[i] for i in new], placed


def derive(bundle, k12=None, k13=None):
    k12, k13 = k12 or K12(), k13 or K13()
    stub = k12.stub(bundle)
    cls, placed = _order(classes_mod.classes(k12, bundle))
    meta_base = dict(base12=0xfffffff0073dc1d0, base12_n=13, base13=k13.symbols["__ZTV11OSMetaClass"], base13_n=14)
    out_classes, unresolved = [], []
    for c in cls:
        base = c["base"]
        base = {"of": placed[base["of"]]} if "of" in base else {"external": base.get("name"), "meta": base.get("meta")}
        if not c["vtable"]:
            unresolved.append(f"{c['name']} 没有类虚表（抽象类，按无虚表处理）")
        if not c["meta_vtable"]:
            unresolved.append(f"{c['name']} 找不到元类虚表")
        out_classes.append(dict(name=c["name"], size=c["size"], vtable=c["vtable"], slots=c["slots"], base=base,
                                meta=dict(vtable=c["meta_vtable"], slots=c["meta_slots"], **meta_base), meta_object=c["meta"],
                                init=c["init"]))
    inits = [p for p in _pointers(k12.kernel, "__kmod_init") if stub.code <= p < stub.end]
    terms = [p for p in _pointers(k12.kernel, "__kmod_term") if stub.code <= p < stub.end]
    if "Virtual" in k12.kexts[bundle]:
        start = stop = None                                              # 虚拟 kext 没有自己的 kmod 起止函数（建造时落到 13 的空函数）
    else:
        index = k12.kexts[bundle]["ModuleIndex"]
        info = _pointers(k12.kernel, "__kmod_info")[index]
        raw = k12.kernel.read(info, 0xc8)
        start, stop = (va_of(struct.unpack_from("<Q", raw, o)[0]) for o in (0xb4, 0xbc))
    return dict(classes=out_classes, init=inits, term=terms, kmod_name=bundle,
                kmod_version=k12.kexts[bundle]["CFBundleVersion"], kmod_start=start, kmod_stop=stop,
                unresolved=unresolved)
