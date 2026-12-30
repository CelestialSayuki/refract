"""同一版系统、不同机型的两个内核之间换算地址：补丁里的地址只按一个内核（参照）写，别的机型构建时换算。

同一份 IPSW 里几个机型的内核，本体逐字节相同，共有的 kext 也是同一次编译（LC_UUID 相同），只是每个 kext 的各段被排到了
不同的位置。所以地址按“哪个 kext、哪一段、段内偏移”换算是精确的，不用猜；本体的地址不变。

只有一边才有的 kext（显示、GPU、触摸、电源管理这些随芯片换的）换算不了，由芯片层的 moved 表 {参照地址: 目标地址} 逐个给出；
两样都没有就报错，不会静默打错地方。

换算的是原版内核的地址。换算后指令里的相对引用（adrp、跨段 add）会随段间距离变，核对原指令时要留意；
同一段内的 bl/b 不变。
"""
import bisect
from functools import lru_cache
from importlib import import_module

from patches.lib.kernel.image import Kernel

LC_UUID = 0x1b
LOW, HIGH = 0xfffffff000000000, 0xffffffff00000000      # 这个范围里的整数当内核地址，指令字、长度都到不了


def _layout(kernel):
    """{kext: (UUID, {段名: (起始, 大小)})}；只有接口、没有代码的条目不算。"""
    out = {}
    for bundle, info in kernel.kexts.items():
        header = info.get("_PrelinkExecutableLoadAddr")
        if header is None or "_PrelinkInterfaceUUID" in info:
            continue
        uuid = next((raw[8:24] for cmd, raw in kernel.commands(kernel.offset(header)) if cmd == LC_UUID), None)
        out[bundle] = uuid, {s["name"]: (s["vm"], s["vs"]) for s in kernel.ksegments(bundle) if s["vs"]}
    return out


class Locator:
    def __init__(self, reference, target, moved=()):
        """reference、target：原版内核文件；moved：换算不了的地址 {参照: 目标}。"""
        a, b = Kernel(reference), Kernel(target)
        self.moved = dict(moved)
        self.body = [(s["vm"], s["vm"] + s["vs"]) for s in a.segs if not s["name"].startswith(("__PRELINK", "__PLK"))]
        same = {s["name"]: s for s in b.segs}
        for s in a.segs:
            t = same.get(s["name"])
            if s["name"] in ("__TEXT_EXEC", "__DATA_CONST", "__DATA") and (
                    t is None or t["vm"] != s["vm"] or a.data[s["fo"]:s["fo"] + s["fs"]] != b.data[t["fo"]:t["fo"] + t["fs"]]):
                raise ValueError(f"两个内核的 {s['name']} 不同：不是同一次编译，地址不能换算")
        old, new = _layout(a), _layout(b)
        self.spans = sorted((lo, lo + size, bundle, new[bundle][1].get(name) if bundle in new and new[bundle][0] == uuid else None, size)
                            for bundle, (uuid, segments) in old.items() for name, (lo, size) in segments.items())
        self.lows = [s[0] for s in self.spans]

    def __call__(self, va):
        if va in self.moved:
            return self.moved[va]
        if any(lo <= va < hi for lo, hi in self.body):
            return va
        i = bisect.bisect_right(self.lows, va) - 1
        if i < 0 or va >= self.spans[i][1]:
            raise ValueError(f"{va:#x} 不在参照内核的任何一段里")
        lo, _, bundle, there, size = self.spans[i]
        if there is None or there[1] != size:
            raise ValueError(f"{va:#x} 在 {bundle} 里，目标内核没有同一份：要在 moved 表里写明")
        return va - lo + there[0]

    def translate(self, value):
        """把 value（整数、字节串、元组、列表、字典，可嵌套）里的内核地址都换算好，其余原样。"""
        if isinstance(value, bool) or not isinstance(value, (int, tuple, list, dict)):
            return value
        if isinstance(value, int):
            return self(value) if LOW < value < HIGH else value
        if isinstance(value, dict):
            return {self.translate(k): self.translate(v) for k, v in value.items()}
        return type(value)(self.translate(v) for v in value)


class _Same:
    """目标用的就是参照内核：原样。"""
    def __call__(self, va):
        return va

    def translate(self, value):
        return value


@lru_cache(maxsize=None)
def _load(reference, target, moved):
    return Locator(reference, target, import_module(moved).MOVED if moved else ())


def locator(t):
    """按目标清单 t 给出换算：kernel_reference（参照内核的固件件名）、kernel_moved（芯片层 moved 表的模块名）。没写就是参照内核自己。"""
    reference = t.get("kernel_reference")
    if not reference:
        return _Same()
    from core import firmware
    target = t["derived"]["kernel"].rsplit("/", 1)[0] + "/kernel.raw"
    return _load(str(firmware.get(reference)), str(firmware.get(target)), t.get("kernel_moved"))
