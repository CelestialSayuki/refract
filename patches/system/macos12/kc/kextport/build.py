"""macOS 12 kext 移植进宿主 iOS 内核（流水线步骤 kc.kextport）。

源是同版本 macOS 的 fileset KC（带符号）；宿主内核里同名 kext 没有符号，按 iosmap / iosalias 恢复，
iOS 内核缺的接口走 shims。
- IOHIDSystem（子集）：macOS 上 IOHIDSystem.kext 是无代码的 personality，类在 IOHIDFamily 里；iOS 的
  IOHIDFamily 是 macOS 版去掉这 22 个类。拆出来做成带代码的 IOHIDSystem kext，共有类链到宿主 IOHIDFamily。
- WHOLE：整 kext 照搬。iOS 已有同名的（Sandbox、AppleMatch）替换掉：iOS 条目改名停用。
不移植：Mac 硬件驱动；依赖 corecrypto/SRP C 接口的（smbfs、afpfs、AppleEncryptedArchive）；依赖内核未编入
功能的（kext.triggers/autofs 要 vnode trigger，BootCache 要 mountroot 钩子）；acfs（OSMalloc）、pppoe（nke.ppp C 接口）；
AppleSystemPolicy（MAC 策略带 NOTLATE，iOS 上它按 IOBSD 匹配启动时 mac_late 已置位，注册被拒）；
InvalidateHmac（Mac 休眠镜像 HMAC，start 要 SEP 休眠设备树节点）；cddafs（要 IOCDStorageFamily，其 vtable 依赖 iOS IOStorageFamily 里恢复不出的 IOPartitionScheme 方法）。
"""
import copy
import re

from patches.lib.kernel.image import Kernel
from patches.system.macos12.kc.kextport import abi, hostvt, iosalias
from patches.system.macos12.kc.kextport.fileset import Fileset
from patches.system.macos12.kc.kextport.insert import insert
from patches.system.macos12.kc.kextport.iosmap import IOSMap
from patches.system.macos12.kc.kextport.port import Port, by_size

PAGE = 0x4000
IOHIDSYSTEM = dict(
    bundle="com.apple.iokit.IOHIDSystem",
    source="com.apple.iokit.IOHIDFamily",
    path="/System/Library/Extensions/IOHIDFamily.kext/Contents/PlugIns/IOHIDSystem.kext",
    classes="IOHIDAction IOHIDActionQueue IOHIDConsumer IOHIDDeviceShim IOHIDEventRepairDriver "
            "IOHIDEventSystemUserClient IOHIDKeyboard IOHIDKeyboardDevice IOHIDKeyboardEventDevice "
            "IOHIDParamUserClient IOHIDPointing IOHIDPointingDevice IOHIDPointingEventDevice IOHIDSystem "
            "IOHIDUserClient IOHIDWorkLoop IOHIDevice IOHIKeyboard IOHIKeyboardMapper IOHIPointing IOHITablet "
            "IOHITabletPointer".split(),
    helpers=["IOHIDSystemCursorHelper", "IOFixedPoint64", "IOFixed64"],   # 非 OSObject 的辅助类
    personalities={"com.apple.iokit.IOHIDFamily": ["IOHIDSystem"]},       # macOS 写在 IOHIDFamily 的 plist 里
)
WHOLE = [
    # 安全：Sandbox（换掉 iOS 版，平台策略不再要求 iokit-user-client-class）及其规则引擎、隔离、ES、系统策略
    "com.apple.kext.AppleMatch", "com.apple.security.sandbox", "com.apple.security.quarantine",
    "com.apple.iokit.EndpointSecurity",
    "com.apple.AppleFSCompression.AppleFSCompressionTypeDataless", "com.apple.iokit.IOKitRegistryCompatibility",
    # 文件系统
    "com.apple.filesystems.hfs.encodings.kext", "com.apple.filesystems.msdosfs", "com.apple.filesystems.exfat",
    "com.apple.filesystems.cd9660", "com.apple.filesystems.udf", "com.apple.filesystems.ntfs",
    "com.apple.filesystems.webdav", "com.apple.driver.AppleFileSystemDriver",
    # 蓝牙：IOBluetoothFamily 在 IOResources 上建 IOBluetoothHCIController，macOS bluetoothd 等它出现才起协议栈
    "com.apple.iokit.IOBluetoothFamily",
    # 其它
    "com.apple.nke.applicationfirewall", "com.apple.kext.mcx.alr",
    "com.apple.driver.mDNSOffloadUserClient", "com.apple.iokit.IOGraphicsFamily",
]

UART_BLUETOOTH = "com.apple.iokit.IOBluetoothHostControllerUARTTransport"
# 开机不匹配、等 provider 有了这个属性再匹配的 kext（macos11 的 kc.bluetooth 在固件就绪后加上）；
# 单独的分类：默认分类已被 IOSerialBSDClient 占着
LATE = {UART_BLUETOOTH: "refract-bluetooth-ready"}


HOST_STORAGE = ("com.apple.iokit.IOStorageFamily", "com.apple.filesystems.apfs", "com.apple.iokit.EncryptedBlockStorage")


def _keep(names):
    pref = tuple(f"{len(c)}{c}" for c in names)

    def keep(n):
        m = re.match(r"__Z(?:ZN|N|TVN|TV)K?(\d+)", n)
        return bool(m) and n[m.start(1):].startswith(pref)
    return keep


XNU_RESERVE = 0x40000      # 代码区多扩的空间：xnu 步骤（之后执行）的 C 移植代码放这里，原有空隙放不下


def _align(v, a=PAGE):
    return (v + a - 1) & ~(a - 1)


class _Ported:
    """对另一个移植 kext 的引用：规划阶段只确认名字属于它（占位 1）；emit 阶段要求它已经 emit。"""

    def __init__(self, fs, bundle):
        self.fs, self.b, self.port, self._exp = fs, bundle, None, None

    def resolve(self, name):
        if self.port is not None and getattr(self.port, "emitted", False):
            if self._exp is None:
                self._exp = self.port.exports()
            return self._exp.get(name)
        if getattr(self, "frozen", False):
            raise ValueError(f"{self.b} 还没 emit，依赖顺序不对")
        s = self.fs.syms.get(name)
        return 1 if s and s[1] == self.b else None


class _Host:
    """宿主 iOS kext：iosmap 恢复的名字 + iosalias 形态定位的导出。"""

    def __init__(self, m, alias):
        self.m, self.alias = m, alias

    def resolve(self, name):
        return self.alias.get(name) or (self.m.resolve(name) if self.m else None)


class _Deps(dict):
    def __init__(self, fs, host, ksyms, ported):
        super().__init__()
        self.fs, self.host, self.ksyms, self.ported = fs, host, ksyms, ported
        self.alias = {iosalias.AMFI: iosalias.amfi(host, ksyms)}

    def get(self, b, default=None):             # Port 用 .get：要走 __missing__ 懒构造
        return self[b]

    def __missing__(self, b):
        if b in self.ported:
            v = self.ported[b]
        elif b in self.host.kexts:
            try:
                m = IOSMap(self.fs, self.host, b, self.ksyms)
            except Exception:
                m = None
            v = _Host(m, self.alias.get(b, {}))
        else:
            v = None
        self[b] = v
        return v


def _base_info(fs, bundle):
    info = copy.deepcopy(fs.kinfo[bundle])
    for key in [k for k in info if k.startswith("_")]:
        del info[key]
    info["CFBundleSupportedPlatforms"] = ["iPhoneOS"]
    return info


def _libs(info, fs, host, ported):
    """依赖版本改成宿主（或移植进来的）实际版本，OSKext 按 compatible ≤ 要求 ≤ 版本 解析。"""
    libs = info.get("OSBundleLibraries", {})
    for lib in list(libs):
        if lib in ported:
            libs[lib] = fs.kinfo[lib]["CFBundleVersion"]
        elif lib in host.kexts and not lib.startswith("com.refract."):
            libs[lib] = host.kexts[lib]["CFBundleVersion"]
        else:
            info.setdefault("_missing", []).append(lib)
    return info


def _hid_info(fs, spec):
    info = _base_info(fs, spec["bundle"])
    pers = info.setdefault("IOKitPersonalities", {})
    for src, names in spec.get("personalities", {}).items():
        for n in names:
            pers[n] = copy.deepcopy(fs.kinfo[src]["IOKitPersonalities"][n])
    for p in pers.values():
        p["CFBundleIdentifier"] = p["IOPersonalityPublisher"] = spec["bundle"]
    if not pers:
        raise ValueError(f"{spec['bundle']} 没有 personality，类不会被匹配")
    info["_PrelinkBundlePath"] = spec["path"]
    return info


def _order(bundles, fs):
    """依赖在前。"""
    out, seen = [], set()

    def visit(b):
        if b in seen:
            return
        seen.add(b)
        for lib in fs.kinfo[b].get("OSBundleLibraries", {}):
            if lib in bundles:
                visit(lib)
        out.append(b)
    for b in bundles:
        visit(b)
    return out


def build(input_path, output_dir, mac_kernel, skip=(), extra=()):
    whole = [b for b in (*WHOLE, *extra) if b not in skip]
    fs = Fileset(mac_kernel)
    host = Kernel(input_path)
    ksyms = host.symbols()
    ported = {b: _Ported(fs, b) for b in whole}
    deps = _Deps(fs, host, ksyms, ported)
    items, errors = [], {}
    order = _order(whole, fs)
    ports = {b: Port(fs, ksyms, b, deps=deps) for b in order}
    funcs = [(port, o) for port in ports.values() for o in port.objs if o.kind == "func"]
    for (port, o), refs in zip(funcs, by_size(lambda part: [port.code_refs(o) for port, o in part], funcs, lambda x: x[1].end - x[1].start)):
        port.refs[o.start] = refs                   # 反汇编占大头，又互不相干：几个 kext 合在一起分
    for b in order:
        port = ports[b]
        port.plan()
        ported[b].port = port
        if port.errors:
            errors[b] = port.errors[:6]
        info = _libs(_base_info(fs, b), fs, host, ported)
        if info.pop("_missing", None):
            errors.setdefault(b, []).append(("依赖", f"宿主没有 {fs.kinfo[b]['OSBundleLibraries']}"))
        for p in info.get("IOKitPersonalities", {}).values() if b in LATE else ():
            p.update(IOMatchCategory=b, IOPropertyMatch={LATE[b]: True})
        info["_PrelinkBundlePath"] = fs.kinfo[b].get("_PrelinkBundlePath", f"/System/Library/Extensions/{b}.kext")
        items.append((port, b, info))
    spec = IOHIDSYSTEM
    src = spec["source"]
    hidmap = IOSMap(fs, host, src, ksyms)
    # 宿主已有的类不再带（iOS 14 有 IOHIDAction 等三个）：同名类注册两次，内核装载时 panic
    classes = [c for c in spec["classes"] if c not in hidmap.classes]
    hid = Port(fs, ksyms, src, keep=_keep(classes + spec["helpers"]), deps={src: hidmap})
    hid.plan(hid.init_funcs(classes))
    if hid.errors:
        errors[spec["bundle"]] = hid.errors[:6]
    if errors:
        raise ValueError(f"未解引用：{errors}")
    for v in ported.values():                       # 规划完：之后再解析到未 emit 的移植 kext 就是顺序错
        v.frozen = True
    items.append((hid, spec["bundle"], _libs(_hid_info(fs, spec), fs, host, ported)))
    disc = abi.DiscMap(fs)                          # 宿主 iOS kext 类按 iOS 实际布局换槽
    for b in HOST_STORAGE:                          # 存储类的派生类（核对 iOS 实际长度用）
        deps[b]
    maps = {b: v.m for b, v in deps.items() if isinstance(v, _Host)}
    maps[src] = hid.deps[src]
    over, vt_report = hostvt.overrides(fs, host, maps)
    disc.override(over)
    for p, _, _ in items:
        p.disc = disc

    code = sum(sum(o.end - o.start for o in p.inc if o.kind == "func") + 0x2000 for p, _, _ in items)
    code += XNU_RESERVE
    text = sum(p.segs["__TEXT"]["vs"] + 0x2000 for p, _, _ in items)
    data = sum(sum(p.segs[s]["vs"] for s in ("__DATA", "__DATA_CONST") if s in p.segs) + 0x8000
               for p, _, _ in items)
    plist = 0x10000 + sum(len(str(i)) * 2 + 6 * sum(p.segs[s]["vs"] for s in ("__DATA", "__DATA_CONST")
                                                    if s in p.segs) // 8 for p, _, i in items)
    sizes = (_align(code), _align(text), _align(data), _align(plist))
    replaced = [b for b in whole if b in host.kexts]
    report = insert(input_path, output_dir, items, sizes, replaced=replaced)
    report["ported"] = [b for _, b, _ in items]
    report["host_vtables"] = vt_report
    return report
