"""移植配置：引擎对哪两个内核、用哪套人工核实的事实干活。

一份配置 = 一个 Python 模块里的大写名字（见 EMPTY 的说明；没写的按空处理）。引擎各模块在导入时取当前配置，所以一个进程只干一份：
要换配置，先 use() 再导入引擎的其他模块；已经定下来之后再换会报错。命令行工具用环境变量 REFRACT_PORT 选。
"""
import importlib
import os
import subprocess
import sys
from pathlib import Path

from core import firmware, native

ROOT = Path(__file__).resolve().parents[4]
EMPTY = dict(
    NAME="",                    # 派生数据目录名（ipsw/cache/derived/<NAME>/）
    SPLIT_OLD=False,            # 旧内核是分段预链接的（13 及以后），不是 12 那种合并式
    DEEP_NEW=False,             # 新内核里有没优化编译的 kext（14 起的 IOMobileGraphicsFamily）：认类要用更全的那套认法补（SPLIT_OLD 时本来就用）
    STEPS={},                   # 保留类从旧内核到新内核的槽号和字段差异（steps.load）；有它的类不再自己推
    OWN_SHIFT={},               # {基类: 位移}：基类大小变了，搬过来的子类自己的字段挪多少；写了这项，没列的基类缩小时子类留在原位
    SLOT_SHIFT=0,               # 槽 ≥12 的统一位移：12→13 在 OSMetaClassBase 插了 Dispatch，是 1
    SAME_AS={},                 # 旧 kext → 新内核里改了名的同一个 kext（或同族近亲），全内核匹配时当成一个模块
    NATIVE=None,                # 另一份同版本内核，里面有要搬的 kext 的原生版本：拿来对照虚调用，见 witness.py
    NATIVE_AS={},               # 旧 kext → NATIVE 里改了名的后继（AppleCS42L81Audio → AppleCS42L83Audio）
    REPLACED=frozenset(),       # 新内核里也有、但整个换成旧内核那份的 kext（写进 ORDER，底座先剥掉）：当新内核里没有它
    UNBORN=frozenset(),         # 搬过来但不会有对象的抽象类（有纯虚槽、旧内核里没有子类）：推成它的对象其实是别的类，槽号和字段都不动
    KEPT_IN={},                 # 类 → 新内核里定义它的 kext：旧 kext 自带、新内核里换了 kext 的类，用新内核的那份
    GONE_SLOTS={},              # {基类: {旧槽}}：新内核的基类删掉了的虚函数，子类的实现留着不放进虚表；kext 自己还经这个槽调用的话照样报没定论
    DIRECT={},                  # {(基类, 旧槽): 新内核原版地址}：新内核里不再是虚函数、参数和语义没变的，虚调用改成直接调用；("own", 旧地址) 是 kext 自己的函数
    NEW_SLOTS={},               # {基类: {新槽: 新内核原版地址}}：新内核里基类新变成纯虚的槽，由这个函数顶上；要用自己的函数写 ("own", 旧地址)
    INTERFACES={},              # {基类: {对象内偏移: {接口槽: 旧槽}}}：基类新内嵌的接口对象，接口方法转给子类在旧槽里的实现
    WORDS={},                   # {旧指令地址: (旧指令, 新指令)}：引擎看不出来或改不了、人工核对过的改动（例如常量当下标的循环）；一条放不下就给一串，走跳板（不能有相对跳转）
    TRAMPS={},                  # {kext: 改写跳板上限}：WORDS、挪了偏移的字段特别多的 kext 单独放宽
    CALL_AFTER={},              # {旧 bl 地址: (放着对象的寄存器, 新槽)}：新内核的基类多了要驱动来通知的虚函数，这个调用做完后接着调；寄存器要是被调用者保存的
    INLINE={},                  # {旧外部函数: 指令}：只有一条指令的小函数，新内核里内联没了；调用处直接换成这条（偏移按新内核写）
    HOOKS={},                   # {kext: {旧地址: (代码, 缓冲区字节数)}}：这条指令换成一段代码，做完回到下一条；代码里的 ("data", 寄存器) 是取缓冲区地址的两条
    WRITTEN={},                 # {旧外部函数: 指令表，或照抄旧内核的前几条}：新内核里全被内联、没有单独一份的小函数，补写一份
    RENAMED={},                 # 旧类名 → 新内核里的名字（原名可能被不相干的新类占用，不能按名字配）
    ORDER=(), FAMILIES={}, NO_MATCH={}, A_FAMILIES=(), VIRTUAL={}, NAME_MATCH_ALIASES=(),      # 搬哪些 kext、怎么分组
    KALLOC_FLAGS=0,             # 新内核要求每个 kalloc_type / kalloc_var view 带的标志位；旧内核里有没带的 kext，搬过来时补上
    PERSONALITIES=True,         # 新内核里代码现成、只差机型配置的驱动，把旧内核的匹配信息也搬过去（整机移植要，只搬几个驱动时关）
    PERSONALITY_SOURCE=None,    # 匹配信息从哪份旧内核取，默认 K12_PATH；同代另一机型的内核只差匹配信息时用
    ADDED_PROPERTIES={},        # {kext: {personality: {键: 值}}}：新系统的同类驱动自己写、旧驱动没有的服务属性
    STRICT_FIELDS=False,        # 哪个类都没用过的字段访问也要有定论：小驱动开；自带大量私有结构体的（显卡、无线）误报太多，不开
    KNOWN_META={}, KEPT_VSLOTS={}, FACTS={}, MOVED_FIELDS={}, INNER_FIELDS={}, GROWN_STACK={}, NOOP_OWNERS=frozenset(), NOOP_ADDRESSES=frozenset(),
    SITE_SEEDS={}, RECEIVER_SEEDS={}, RET_SEEDS={}, FIELD_PRIOR={}, PLAIN_ALIASES={}, FIELD_SEEDS={}, STRUCT_TYPES=(), CALL_SEEDS={}, LOAD_SEEDS={},
    EXT_RET={}, SLOT_RET={}, MANUAL={},                                                        # 类型
    ENUMS={}, CALL_ARGS={}, CODE_EDITS={}, GRAFTS={}, METHOD_TABLES={}, DATA_EDITS={}, EXTENT={},
    SETTLED={}, SETTLED_FIELDS={}, SETTLED_CALLS={}, SETTLED_PLAIN={}, ABSENT={"*": set()}, ACCEPTED={}, IDLE={},   # 查明不用改的；IDLE：{整个不会执行的 kext: 理由}
)

_chosen = _current = None


def rehome(table, old, new):
    """按 old 那份内核的地址登记的 {地址: 值}，换成同版本另一机型 new 的地址：同名驱动代码相同，只是放的位置不同。new 里没有这个驱动、或代码不一样长的丢掉（真用得到时引擎会报没有对应）。"""
    from patches.lib.kernel.image import Kernel
    old, new = Kernel(old), Kernel(new)
    code = lambda k, b: next((s for s in k.ksegments(b) if s["name"] == "__TEXT_EXEC"), None)
    spans = [(b, s) for b, i in old.kexts.items() if "_PrelinkExecutableLoadAddr" in i and "_PrelinkInterfaceUUID" not in i and (s := code(old, b))]
    out = {}
    for address, value in table.items():
        bundle, seg = next((b, s) for b, s in spans if s["vm"] <= address < s["vm"] + s["vs"])
        there = code(new, bundle) if bundle in new.kexts else None
        if there and there["vs"] == seg["vs"]:
            out[address - seg["vm"] + there["vm"]] = value
    return out


class Port:
    """配置模块里的 LATER = (名字, …), 函数：这几项要等很久（版本差异表还在后台算），头一次用到其中一项才调函数取 {名字: 值}。"""

    def __init__(self, module):
        self.module = module.__name__
        self.__dict__.update(EMPTY)
        self.__dict__.update({k: v for k, v in vars(module).items() if k.isupper()})
        for key in ("K12_PATH", "K13_PATH", "NATIVE", "PERSONALITY_SOURCE"):                    # 写成“机型-版本/名字”的，用到这份配置时才从 IPSW 取
            if isinstance(value := getattr(self, key), str):
                setattr(self, key, firmware.get(value))
        self.derived = ROOT / "ipsw/cache/derived" / self.NAME
        self._names, self._later = getattr(module, "LATER", ((), None))
        for name in self._names:
            self.__dict__.pop(name, None)

    def __getattr__(self, name):
        if name.startswith("_") or not self._later:
            raise AttributeError(name)
        self.settle()
        return self.__dict__[name]

    def settle(self):
        """LATER 那几项取齐。"""
        if self._later:
            later, self._later = self._later, None
            found = later()
            if extra := set(found) - set(self._names):
                raise ValueError(f"LATER 没登记这几项，会盖掉配置里已有的：{sorted(extra)}")
            self.__dict__.update(found)

    @property
    def staged(self):
        """配了版本差异表没有。只看有没有，不等它算完。"""
        return bool(self._later or self.STEPS)

    def values(self, names):
        """{名字: 值}，只要配置里有的。"""
        return {k: getattr(self, k) for k in names if k in self.__dict__ or k in EMPTY}


def use(module):
    """选配置（模块名）。"""
    global _chosen
    if _current and _current.module != module:
        raise RuntimeError(f"移植配置已经定为 {_current.module}，不能再换成 {module}")
    _chosen = module


def current():
    global _current
    if _current is None:
        _current = Port(importlib.import_module(_chosen or os.environ["REFRACT_PORT"]))
    return _current


def ahead(module, **env):
    """构建一开始就调：后台导入这份配置。配置导入时会让函数配对、版本差异表开算，真正要用时已经算了一阵。"""
    native.ahead(ROOT / "patches/lib/epitaxy")
    subprocess.Popen([sys.executable, "-c", "from patches.lib.epitaxy.classes import port; port.current()"], cwd=ROOT, stdout=subprocess.DEVNULL,
                     env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "REFRACT_PORT": module, **env})


def reload():
    """配置模块重新执行一遍，取值就地换掉：引擎各模块手里拿的还是同一个对象。"""
    _current.__init__(importlib.reload(sys.modules[_current.module]))
