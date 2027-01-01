"""把 J72（A7）的驱动搬进 14～17 的内核，说明见 docs/j72/15-17.md。纯离线。

    python3 -m patches.device.s5l8960x.kc.native_build <14|15|16|17> [--strip | --stripped] [--input <打过启动补丁的内核>] <输出目录>

底座 = 原版 A8 / A8X 内核剥掉 J72 用不到的驱动，再扩容。--direct：驱动从原机 12.5.8 直接搬（native.py），不经过 13.7 的合成内核。
"""
import os
import re
import struct
import subprocess
import sys
from pathlib import Path

from patches.lib.epitaxy import show
from patches.lib.epitaxy.classes import port

VERSION = next((a for a in sys.argv[1:] if a in ("14", "15", "16", "17")), "14")
PORT = f"patches.device.s5l8960x.ios{VERSION}.kc."
port.use(PORT + "native")

from patches.device.s5l8960x.kc import wifi_stats                      # noqa: E402
from patches.device.s5l8960x.kc.common import ROOT, USB, new              # noqa: E402
from core.target import device                                   # noqa: E402
from patches.device.s5l8960x.kc import wifi_abi                    # noqa: E402
from patches.device.s5l8960x.kc.native_source import BOARD              # noqa: E402
from patches.lib.epitaxy import isa                                      # noqa: E402
from patches.lib.kernel import kc_expand, strip                                 # noqa: E402
from patches.lib.kernel.image import Kernel                                   # noqa: E402
from patches.lib.epitaxy.classes.transplant import HOSTS_BY_KIND, _alloc, _claims      # noqa: E402
from patches.lib.epitaxy.classes.kc import KC                       # noqa: E402

# 按 J72 设备树核对过：CS42L81、SPU（触摸）、H6 相机、Oscar、TriStar、AppleUSBHostT7000（也管 s5l8960x 的 USB）都用得上，不剥
# 功放驱动只留本机那种（机型定义的 amp）
AMPS = rf"(?!(?i:{device(BOARD)['amp']}))(?:CS35L|MAX98721)"
UNUSED = re.compile(r"(?<!USBHost)T7000|T7001|AGXG4|AGXFirmwareKextG4|H7ADBE|D2186|D2207|BCMWLANBusInterfacePCI|BCMWLANCore$|" + AMPS + r"|SN2400|Stockholm|Mesa|"
                    r"BiometricS|H7Camera|Baseband|SSE$|\.ApplePMGR$" + (r"|IO80211Family|corecapture|IOgPTPPlugin|IOImageLoader|AppleOLYHAL|BCMWLANFirmware" if int(VERSION) > 15 else ""))
# 核对过不是引用：corecrypto、Libm 代码区里的数据，LSKDIOKit 的混淆死分支，还有 adrp 的寄存器后来换了值的
strip.IGNORED_BRANCH_SOURCES += ("com.apple.kec.corecrypto", "com.apple.kec.Libm", "com.apple.driver.LSKDIOKit")
strip.IGNORED_SITES = frozenset({14: (0xfffffff006cbafe4, 0xfffffff006ce0f6c), 15: (0xfffffff006c44d30,), 16: (0xfffffff006a21ae4,), 17: (0xfffffff0069b8b48, 0xfffffff00652f8d0, 0xfffffff006b1c694, 0xfffffff006337734, 0xfffffff005f7df20, 0xfffffff005f80b38, 0xfffffff005f80bcc, 0xfffffff005f80e30)}.get(int(VERSION), ()))
# 17 的代码区多 2 MB，给沙盒数据（约 1.4 MB，见 system/ios17/kc/sandbox.py）
SIZES = (0x500000 if VERSION == "17" else 0x300000, 0x100000, 0x100000, 0x100000)
# tvOS 的 AMFI 把「开发者模式强制开启」记进 A8 电源管理的常供电寄存器，等不到那个对象就崩溃；A7 没有这个寄存器，跳过这一段。
# (cbnz 的位置, 跳到哪, 指着 A8 ApplePMGR 的三个表项)
AMFI = {16: (0xfffffff005e4cea0, 0xfffffff005e4cf2c, 0xfffffff006daaa30), 17: (0xfffffff005d3f164, 0xfffffff005d3f1f0, 0xfffffff006d8a800)}
FORCED = {"com.apple.driver.ApplePMGR"}


def amfi(source, output_dir):
    if int(VERSION) not in AMFI:
        return source
    k = Kernel(source)
    data, (site, target, slots) = bytearray(k.data), AMFI[int(VERSION)]
    word = lambda a: struct.unpack("<I", k.read(a, 4))[0]
    if word(site) != isa.cbz(site, target, 8, x=False, nonzero=True):
        raise ValueError(f"{site:#x}: 不是跳到 {target:#x} 的 cbnz")
    ret = next(a for a in range(target, target + 0x1000, 4) if word(a) == 0xd65f03c0)
    at = k.offset(site, 4)
    data[at:at + 4] = struct.pack("<I", isa.b(site, target))
    at = k.offset(slots, 24)
    data[at:at + 24] = struct.pack("<3Q", ret, ret, ret)
    out = output_dir / "kernel.amfi.raw"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(data)
    return out


# 16、17 的用户态按 IOInterfaceName 属性找网卡，再看 IO80211InterfaceRole 是不是 Infrastructure；这两个原来只有 Skywalk 网卡才写。
# IONetworkInterface 写完 "BSD Name" 紧接着补上，后一个只给 IO80211Interface。位置：setProperty("BSD Name", 栈上的名字) 的下一条 ldr x8, [x19]
NAMED = {16: 0xfffffff005ed3c08, 17: 0xfffffff005dc8050}


def interface_name(source, output_dir):
    if int(VERSION) not in NAMED:
        return source
    kc, site = KC(source), NAMED[int(VERSION)]
    set_property = (0xf9400268, 0xf9406908, None, None, 0x910043e2, 0xaa1303e0, 0xd63f0100)      # ldr x8,[x19]; ldr x8,[x8,#0xd0]; adrp/add x1; add x2,sp,#0x10; mov x0,x19; blr x8
    if any(x is not None and struct.unpack("<I", kc.k.read(site - 28 + 4 * i, 4))[0] != x for i, x in enumerate((*set_property, set_property[0]))):
        raise ValueError(f"{site:#x}: 前面不是写 BSD Name")
    claims, texts = _claims(kc), {}
    for s in (b"IOInterfaceName", b"IO80211Interface", b"IO80211InterfaceRole", b"Infrastructure"):
        texts[s] = _alloc(kc, len(s) + 2, 8, ("__PRELINK_DATA",), claims)[0]
    at = _alloc(kc, SIZE := 88, 16, HOSTS_BY_KIND["code"], claims)[0]
    words = lambda *w: struct.pack(f"<{len(w)}I", *w)
    code = words(*set_property[:2]) + isa.address(at + 8, texts[b"IOInterfaceName"], 1) + words(*set_property[4:])
    code += words(0xaa1303e0) + isa.address(at + len(code) + 4, texts[b"IO80211Interface"], 1)
    code += words(isa.bl(at + len(code), kc.k.symbols()["__ZNK15OSMetaClassBase8metaCastEPKc"]), isa.cbz(at + len(code) + 4, at + SIZE - 8, 0))
    code += words(*set_property[:2]) + isa.address(at + len(code) + 8, texts[b"IO80211InterfaceRole"], 1) + isa.address(at + len(code) + 16, texts[b"Infrastructure"], 2) + words(*set_property[5:])
    code += words(set_property[0], isa.b(at + len(code) + 4, site + 4))
    if len(code) != SIZE:
        raise ValueError(f"补属性的代码长 {len(code)}")
    data = bytearray(kc.k.data)
    for a, raw in ((at, code), (site, words(isa.b(site, at))), *((a, s + b"\0\xff") for s, a in texts.items())):
        o = kc.k.offset(a, len(raw))
        data[o:o + len(raw)] = raw
    out = output_dir / "kernel.named.raw"
    out.write_bytes(data)
    return out


# 15 的“这个地址在哪个内存区”：(地址, 区指针放哪, 要不要清越界记录, 越界偏移放哪)，不在任何区里就不写。
# 16 同一类型可能分在几个区里，不能只比一个，见 HEAPS
ZONE_OF = {15: 0xfffffff0071c9fb8}
# 16 起每个区带堆编号，不带类型的 new 用 3 号堆：
# (delete 里按类型释放的 bl, 按类型释放, 按堆释放, 不带类型的堆, 页大小位数, 页表指针, 区的编号表, 按类型释放里读页大小位数的指令)
HEAPS = {16: (0xfffffff0076a5f4c, 0xfffffff0072029f4, 0xfffffff0071a7528, 0xfffffff0070fce98, 0xfffffff00713b5a0, 0xfffffff0070c2780,
              0xfffffff0070c60c8, 0xfffffff007202a2c),
         17: (0xfffffff0076e1198, 0xfffffff007216ca4, 0xfffffff0071b5a5c, 0xfffffff007105660, 0xfffffff007144a08, 0xfffffff0070ca800,
              0xfffffff0070cd688, 0xfffffff007216cfc)}


def heap_delete(source, output_dir):
    kc = KC(source)
    site, typed, free, heap, shift, pages, zones, load = HEAPS[int(VERSION)]
    wide = isa.ldr_literal(load, shift, 0) & ~(1 << 30)                                 # ldr w?，寄存器号不比
    if kc.k.read(site, 4) != struct.pack("<I", isa.bl(site, typed)) or struct.unpack("<I", kc.k.read(load, 4))[0] & ~0x1f != wide or \
            kc.k.read(site - 0x2c, 4) != struct.pack("<I", 0xaa0203f3) or kc.k.read(site + 0x10, 4) != struct.pack("<I", isa.bl(site + 0x10, free)):       # mov x19,x2（大小）
        raise ValueError("带类型的 delete 和预期不同")
    at = _alloc(kc, 84, 16, HOSTS_BY_KIND["code"], _claims(kc))[0]
    code = [*struct.unpack("<2I", isa.address(at, shift, 8)), 0xb9400108, 0x9ac82829,    # ldr w8,[x8]; asr x9,x1,x8
            *struct.unpack("<2I", isa.address(at + 16, pages, 10)), 0xf940014a, 0x8b29514a,          # ldr x10,[x10]; add x10,x10,w9,uxtw #4
            0x79400149, 0x92402529,                                                      # ldrh w9,[x10]; and x9,x9,#0x3ff
            *struct.unpack("<2I", isa.address(at + 40, zones, 10)), 0xb8697949, 0x53082529,          # ldr w9,[x10,x9,lsl #2]; ubfx w9,w9,#8,#2
            0x71000d3f, isa.b_cond(at + 60, at + 68, 0), isa.b(at + 64, typed),             # cmp w9,#3; b.eq 往下; 照原样
            *struct.unpack("<2I", isa.address(at + 68, heap, 0)), 0xaa1303e2, isa.b(at + 80, free)]  # mov x2,x19
    data = bytearray(kc.k.data)
    for a, words in ((at, code), (site, [isa.bl(site, at)])):
        struct.pack_into(f"<{len(words)}I", data, kc.k.offset(a, 4 * len(words)), *words)
    out = output_dir / "kernel.delete.raw"
    out.write_bytes(data)
    return out


def typed_delete(source, output_dir):
    """15 起 C++ 对象按类型分配、按类型释放。12 的驱动没有类型信息：它们用不带类型的 new 建框架的类（IOReporter、IOAccel* 等一百多处），
    释放时走的是框架的析构函数，内存区对不上就崩。释放前先看对象实际在哪个区：和类型的区一样就照原样，不一样就按不带类型的释放。"""
    if int(VERSION) in HEAPS:
        return heap_delete(source, output_dir)
    if int(VERSION) not in ZONE_OF:
        return source
    kc = KC(source)
    symbols, zone_of = kc.k.symbols(), ZONE_OF[int(VERSION)]
    typed, plain = symbols["_OSObject_typed_operator_delete"], symbols["__ZN8OSObjectdlEPvm"]
    first = struct.unpack("<I", kc.k.read(typed, 4))[0]
    if first != 0xa9bc5ff8 or kc.k.read(zone_of + 12, 8) != struct.pack("<2I", 0xa9402929, 0x9100200b):       # stp x24,x23,[sp,#-0x40]!；ldp x9,x10,[x9]; add x11,x0,#8
        raise ValueError("带类型的 delete 或查内存区的函数和预期不同")
    at = _alloc(kc, 88, 16, HOSTS_BY_KIND["code"], _claims(kc))[0]
    code = [isa.cbz(at, at + 80, 1),                                                    # 空指针：照原样
            0xa9bd7bfd, 0x910003fd, 0xa90107e0, 0xa9027fe2,                              # stp x29,x30,[sp,#-0x30]!; mov x29,sp; stp x0,x1,[sp,#0x10]; stp x2,xzr,[sp,#0x20]
            0xaa0103e0, 0x9100a3e1, 0x52800002, 0xd2800003,                              # mov x0,x1; add x1,sp,#0x28; mov w2,#0; mov x3,#0
            isa.bl(at + 36, zone_of),
            0xa94107e0, 0xa94227e2, 0xa8c37bfd,                                          # ldp x0,x1,[sp,#0x10]; ldp x2,x9,[sp,#0x20]; ldp x29,x30,[sp],#0x30
            0xf9400008, 0xeb09011f, 0x54000080,                                          # ldr x8,[x0]（类型的区）; cmp x8,x9; b.eq 照原样
            0xaa0103e0, 0xaa0203e1, isa.b(at + 72, plain), 0xd503201f,                   # mov x0,x1; mov x1,x2; b 不带类型的 delete
            first, isa.b(at + 84, typed + 4)]
    data = bytearray(kc.k.data)
    for a, words in ((at, code), (typed, [isa.b(typed, at)])):
        struct.pack_into(f"<{len(words)}I", data, kc.k.offset(a, 4 * len(words)), *words)
    out = output_dir / "kernel.delete.raw"
    out.write_bytes(data)
    return out


# 15 的 IO80211Controller 把 attachInterface、detachInterface、createInterface（虚槽 214～216）掏空了，自带的驱动只建 Skywalk 网卡；
# IO80211Interface 和框架里用它的地方都还在，15 的 wifid 也认。旧驱动靠这三个建网卡，attachInterface 返回 0 时 start 就失败，照 14 的补回。
# 三个空函数、IONetworkController 的 attachInterface 和 detachInterface、IO80211Interface 的元类；主网卡在控制器的 +0x2d0（14 是 +0x208）
LEGACY = {15: ((0xfffffff0061eb540, 0xfffffff0061eb548, 0xfffffff0061ea574), 0xfffffff005b4a570, 0xfffffff005b4a88c, 0xfffffff0079c04b0)}


# 换接入点时，还在驱动手里的包由 IO80211PeerManager::doFreePacket 转到待回收列表。12、14 只挪 mbuf 指针；15 抄完指针又把 mbuf 放了，
# 等驱动报告发完时再放一次：m_free: freeing an already freed mbuf。自带的驱动不走这条路。cbz x0 → 总是跳过释放
PACKETS = {15: {0xfffffff0061b80dc: (0xb4000060, 0x14000003)}}


def legacy_interface(source, output_dir):
    if int(VERSION) not in LEGACY:
        return source
    kc, (stubs, attach, detach, meta) = KC(source), LEGACY[int(VERSION)]
    empty = ((0x52800000, 0xd65f03c0), (0xd65f03c0,), (0xd2800000, 0xd65f03c0))
    if any(kc.k.read(a, 4 * len(w)) != struct.pack(f"<{len(w)}I", *w) for a, w in zip(stubs, empty)) or \
            any(kc.k.read(a, 4) != struct.pack("<I", 0xa9bd57f6) for a in (attach, detach)):                    # stp x22,x21,[sp,#-0x30]!
        raise ValueError("IO80211Controller 的三个空函数或它们的上一级和预期不同")
    at = _alloc(kc, 240, 16, HOSTS_BY_KIND["code"], _claims(kc))[0]
    enter, leave = (0xa9be4ff4, 0xa9017bfd, 0x910043fd), (0xa9417bfd, 0xa8c24ff4, 0xd65f03c0)                    # stp x20,x19,[sp,#-0x20]!; stp x29,x30,[sp,#0x10]; add x29,sp,#0x10
    words = [*enter, 0xaa0003f3, 0xaa0103f4, isa.bl(at + 20, attach), 0x34000160,                               # mov x19,x0; mov x20,x1; 上一级; cbz w0 结束
             0xf9416a68, 0xb5000068, 0xf9400288, 0xf9016a68,                                                    # 还没有主网卡：记下 [x20]
             0xf9400268, 0xf9415108, 0xaa1303e0, 0x52800001, 0xd63f0100, 0x52800020, *leave]                    # registerService(0); return true
    second = at + 4 * len(words)
    words += [0xf9416808, 0xeb01011f, 0x54000040, 0xd65f03c0, *enter, 0xaa0003f3]                               # 不是主网卡就不管
    words += [isa.bl(at + 4 * len(words), detach), 0xf9016a7f, *leave]
    third = at + 4 * len(words)
    words += [*enter, 0xaa0003f4]
    words += [*struct.unpack("<2I", isa.address(at + 4 * len(words), meta, 0)), 0xf9400008, 0xf9403508, 0xd63f0100, 0xaa0003f3, 0xb4000160,   # 元类的 alloc
              0xf9400268, 0xf942a508, 0xaa1303e0, 0xaa1403e1, 0xd63f0100, 0x370000c0,                           # init(控制器)
              0xf9400268, 0xf9401508, 0xaa1303e0, 0xd63f0100, 0xd2800013, 0xaa1303e0, *leave]                   # 失败就 release，返回空
    data = bytearray(kc.k.data)
    for a, code in ((at, words), *((s, [isa.b(s, to)]) for s, to in zip(stubs, (at, second, third)))):
        struct.pack_into(f"<{len(code)}I", data, kc.k.offset(a, 4 * len(code)), *code)
    for a, (old, new) in PACKETS.get(int(VERSION), {}).items():
        if kc.k.read(a, 4) != struct.pack("<I", old):
            raise ValueError(f"{a:#x} 不是原指令")
        struct.pack_into("<I", data, kc.k.offset(a, 4), new)
    out = output_dir / "kernel.legacy.raw"
    out.write_bytes(data)
    return out


def base(source, output_dir, expand=True):
    """剥掉用不到的驱动再扩容。expand=False 只剥（16 的整机接入要在两步之间打补丁）。"""
    source = amfi(source, output_dir)
    kexts = Kernel(source).kexts
    drop = {b for b in kexts if UNUSED.search(b)} | ({*strip.REMOVE, *strip.OPTIONAL} - {"com.apple.iokit.IODisplayPortFamily"}) & set(kexts)
    drop |= {USB} if int(VERSION) >= 16 else set()          # 换成 12.5.8 的，见 common.py
    while keep := {d for d in drop if any(d in i.get("OSBundleLibraries", {}) for b, i in kexts.items() if b not in drop)} - FORCED:
        drop -= keep                                        # 还有别人依赖的不剥
    while True:
        strip.select = lambda *_, **__: dict.fromkeys(drop, "J72 用不到")
        try:
            stripped = strip.build(source, output_dir / "strip")["output_kernel"]
            return grow(stripped, output_dir) if expand else stripped
        except ValueError as e:                             # 保留区还在引用的也不剥
            keep = {b for b in drop if f'"{b}/' in str(e)}
            if not keep:
                raise
            drop -= keep


def grow(stripped, output_dir):
    out = kc_expand.build(stripped, output_dir / "expand", sizes=SIZES, allow_base_move=True)["output_kernel"]
    if int(VERSION) in wifi_stats.REPORTS:
        out = wifi_stats.install(out, int(VERSION), output_dir)
    return interface_name(legacy_interface(typed_delete(out, output_dir), output_dir), output_dir)


def direct(prepare, output_dir, stripped=None):
    """从 12.5.8 直接搬（另一份移植配置，要另开进程）。触摸的参数也一起搬了。
    派生数据和布局计划只看原版内核，所以先开工；底座（prepare 做）好了，再把路径从标准输入递过去。"""
    command = [sys.executable, "-m", "patches.lib.epitaxy.classes.family_port", "--input", "-", "--out", str(output_dir / "native"), *(["--stripped", str(stripped)] if stripped else [])]
    with show.card(), subprocess.Popen(command, cwd=ROOT, env={**os.environ, "REFRACT_PORT": PORT + "native"}, stdin=subprocess.PIPE, text=True) as process:
        try:
            kernel = prepare()
        except BaseException:
            process.kill()
            raise
        process.communicate(str(kernel))
    if process.returncode:
        raise subprocess.CalledProcessError(process.returncode, command)
    out = output_dir / "native/kernelcache.ported.raw"
    return wifi_abi.install(out, int(VERSION), output_dir) if int(VERSION) > 15 else str(out)


def build(output_dir, source=None, stripped=False):
    """stripped：source 是 base(expand=False) 剥过的（可能又打了别的补丁）。"""
    output_dir = Path(output_dir)
    return direct(lambda: grow(source, output_dir) if stripped else base(source or new(int(VERSION)), output_dir), output_dir, source if stripped else None)


if __name__ == "__main__":
    source = Path(sys.argv[sys.argv.index("--input") + 1]) if "--input" in sys.argv else None
    print(base(source, Path(sys.argv[-1]), expand=False) if "--strip" in sys.argv else build(sys.argv[-1], source, "--stripped" in sys.argv))
