"""tvOS 16.6 的 A8 GPU 用户态驱动 AGXMetalA8 → 能在 8 Plus 16.7.16 用户态里加载的独立 dylib。

tvOS 内核的 AGXAcceleratorG4P 声明 MetalPluginName = AGXMetalA8，但 iPhone 16.7.16 只有 AGXMetalA11，
Metal 找不到驱动，UI 全靠软件合成（第 29 轮"太卡"）。AGXMetalA8 只依赖公共框架，iOS 缓存里都有，
Metal / IOGPU 两边同版本（306.6.6 / 65.60.1），A8 编译器 AGXCompilerCore-S2A8 / AGXCompilerConnection-S2A8
iOS 缓存里本来就带（25.0.0，与 tvOS 同版本）。

做法：复用 15 的 companion 派生流程（patches/lib/dsc_derive/derive.build_one），源 cache 换成
tvOS 20M73、目标 cache 换成 20H392。提取器额外补一处：tvOS 的 libobjc 没有 __objc_scoffs，DyldExtractor
判断不出"方法名相对全局 selector 基址"，会把带 direct 标志（0x40000000）的方法名当成相对自身。
回退为从 __objc_opt_ro（objc_opt_t v16）的 relativeMethodSelectorBaseAddressOffset 取基址，只用于带标志的列表。
LC_BUILD_VERSION 平台 tvOS → iOS（否则 dyld 拒绝装进 iOS 进程，第 30 轮仍卡），Info.plist 平台键同改。
最后按 4K 页重签（A8 内核只认 4K）。bundle 资源（Info.plist、metal_rt.metallib、ds.g4p 等）原样复制。

产物在 ipsw/cache/derived/ios16-20H392/rootfs/agx/，cdhash 写 rootfs/agx.cdhashes。
"""
import os
from pathlib import Path
import plistlib
import re
import shutil
import struct
import subprocess

from patches.lib.dsc_derive.branches import adrp_page

from patches.device.t7000.ios16.impl.rootfs.common import OUT, REPO, put

IOS_CACHE = REPO / "ipsw/cache/derived/ios16-20H392/dyld4k/dyld_shared_cache_arm64"
CACHE = "System/Library/Caches/com.apple.dyld/dyld_shared_cache_arm64"
BUNDLE = "System/Library/Extensions/AGXMetalA8.bundle"
LIBRARY = f"/{BUNDLE}/AGXMetalA8"
WORK = OUT / "agx"
# 内核 AGXAcceleratorG4P 声明 IOGLESBundleName = AGXGLDriver：GLEngine 按这个名字装 GL 驱动。
# iPhone 16.7.16 没有它（A11 走 AppleMetalGLRenderer），EAGLContext 一律 nil → SIS/HDR 视频处理器建不了
# GL 上下文（OIS 拍照卡 Capturing）。tvOS 里它是独立 Mach-O（不在 cache），依赖 iOS cache 全有，只改平台、4K 重签。
GL_BUNDLE = "System/Library/Extensions/AGXGLDriver.bundle"

DETECT_OLD = '''		if objcScoffs is None:
			# Older caches do not have this
			return
'''
DETECT_NEW = '''		if objcScoffs is None:
			# tvOS 16: no __objc_scoffs; direct-selector base from objc_opt_t v16
			for seg in self._libobjcImage.segments.values():
				if b"__objc_opt_ro" in seg.sects:
					optAddr = seg.sects[b"__objc_opt_ro"].addr
					optOff, optFile = self._dyldCtx.convertAddr(optAddr)
					if optFile.readFormat("<I", optOff)[0] == 16:
						base = optFile.readFormat("<q", optOff + 40)[0]
						self._directSelectorBase = optAddr + base
			return
'''
METHOD_OLD = '''		# Remove RELATIVE_METHODS_SELECTORS_ARE_DIRECT_FLAG Flag
		if usesRelativeMethods:
'''
METHOD_NEW = '''		direct = (methodListDef.entsizeAndFlags
			& objc_method_list_t.RELATIVE_METHODS_SELECTORS_ARE_DIRECT_FLAG)

		# Remove RELATIVE_METHODS_SELECTORS_ARE_DIRECT_FLAG Flag
		if usesRelativeMethods:
'''
BASE_OLD = '''					if self._usesObjcRoRelativeNames:
						baseAddr = self._optMethodNamesAddr
						pass
'''
BASE_NEW = '''					if self._usesObjcRoRelativeNames:
						baseAddr = self._optMethodNamesAddr
						pass
					elif direct and getattr(self, "_directSelectorBase", None):
						baseAddr = self._directSelectorBase
						pass
'''


def _extractor(work):
    from patches.lib.dsc_derive import derive
    root = derive.extractor(work)
    fixer = root / "src/DyldExtractor/converter/objc_fixer.py"
    text = fixer.read_text()
    if "_directSelectorBase" not in text:
        for old, new in ((DETECT_OLD, DETECT_NEW), (METHOD_OLD, METHOD_NEW), (BASE_OLD, BASE_NEW)):
            if text.count(old) != 1:
                raise ValueError("DyldExtractor objc_fixer 结构变化")
            text = text.replace(old, new)
        fixer.write_text(text)
    return root


def _pointer(cache, address):
    return struct.unpack("<Q", cache.read(address, 8))[0] & 0xfffffffff     # slide info v2：低 36 位


def _island_target(cache, address):
    """__TEXT_STUBS 跳转岛（adrp x16 + add/ldr + br x16）→ 最终函数地址。"""
    for _ in range(4):
        a, b, c = struct.unpack("<3I", cache.read(address, 12))
        if a & 0x9f00001f != 0x90000010 or c != 0xd61f0200:
            return address
        page = adrp_page(a, address)
        if b & 0xffc003ff == 0x91000210:                    # add x16, x16, #imm
            address = page + ((b >> 10) & 0xfff)
        elif b & 0xffc003ff == 0xf9400210:                  # ldr x16, [x16, #imm]
            address = _pointer(cache, page + ((b >> 10) & 0xfff) * 8)
        else:
            return address
    return address


def _section(data, name):
    from runtime_libraries import segments
    return next((s, x) for s in segments(data) for x in s["sections"] if x["name"] == name)


def _indirect_names(data, name, size):
    """节内每一项在间接符号表里的符号名（链接时 __stubs[i] / __got[i] 对应的导入）。"""
    from runtime_libraries import commands
    cmds = list(commands(data))
    symoff, _, stroff, _ = struct.unpack_from("<4I", data, next(p for k, p, _ in cmds if k == 2) + 8)
    indirect = struct.unpack_from("<I", data, next(p for k, p, _ in cmds if k == 0xb) + 56)[0]
    _, section = _section(data, name)
    first = struct.unpack_from("<I", data, section["command"] + 68)[0]
    result = []
    for i in range(section["size"] // size):
        symbol = struct.unpack_from("<I", data, indirect + (first + i) * 4)[0]
        if symbol & 0xc0000000:
            result.append(None)
            continue
        at = stroff + struct.unpack_from("<I", data, symoff + symbol * 16)[0]
        result.append(bytes(data[at:data.index(0, at)]).decode())
    return result


def _ldr_imm(word):
    if word & 0xffc00000 != 0xf9400000:            # ldr Xt, [Xn, #imm]（无符号偏移）
        raise ValueError(f"不是 ldr x 立即数形式: {word:#x}")
    return ((word >> 10) & 0xfff) * 8


def _plan_got(extracted, cache, *, aliases_by_export=None):
    """dyld4 cache 把各库的 GOT 合并到镜像外（dylddata 子缓存），跳转岛放在 __TEXT_STUBS 子缓存。
    提取出来的代码里，__text 的 `adrp+ldr`、__stubs、__objc_stubs 里 objc_msgSend 那半段都读合并 GOT，
    __text 里少量 `bl` 直接跳跳转岛。本库自己的 __got 在 cache 里被腾空，但间接符号表还记着每个槽的导入名。
    按名字（或同地址的导出别名）把每处引用对到本库 __got 槽，槽里写入 tvOS cache 里的目标地址，
    runtime.rebuild 会把它们变成 bind；指令在最终库上改（_apply_got）。
    __objc_stubs 的选择子那半段读本库 __objc_selrefs，compact 不改 __objc_stubs，也记下来一起改。"""
    from runtime_libraries import segments
    data = bytearray(extracted.read_bytes())
    layout = segments(data)
    text_seg, _ = _section(data, "__text")
    got_seg, got = _section(data, "__got")
    _, selrefs = _section(data, "__objc_selrefs")
    base = text_seg["vm"]
    names = _indirect_names(data, "__got", 8)
    stub_names = _indirect_names(data, "__stubs", 12)
    index = {n: i for i, n in enumerate(names) if n}
    values, refs, aliases = {}, [], {}

    def inside(address):
        return any(s["vm"] <= address < s["vm"] + s["size"] for s in layout if s["name"] != "__LINKEDIT")

    def word(address):
        segment = next(s for s in layout if s["vm"] <= address < s["vm"] + s["filesize"])
        return struct.unpack_from("<I", data, segment["file"] + address - segment["vm"])[0]

    def names_at(value):
        location = cache.section_at(value)
        if location is None:
            return []
        image = location[0]
        if image.path not in aliases:
            table = {}
            for name, vm in image.exports.items():
                table.setdefault(vm, []).append(name.decode())
            aliases[image.path] = table
        return aliases[image.path].get(value, [])

    def slot_for(value, name=None):
        candidates = ([name] if name else []) + names_at(value)
        if aliases_by_export:
            candidates += [aliases_by_export[n] for n in candidates if n in aliases_by_export]
        found = next((index[n] for n in candidates if n in index), None)
        if found is None:
            # re-export 出来的名字没有自己的地址（___chkstk_darwin → libsystem_pthread 的 ____chkstk_darwin）
            bare = {n.lstrip("_") for n in candidates}
            matches = [i for n, i in index.items() if n.lstrip("_") in bare]
            found = matches[0] if len(matches) == 1 else None
        if found is None and name and "<redacted>" in index:
            found = index["<redacted>"]                 # __got[0] 名字被抹掉，对应 __stubs[0]
        if found is None:
            raise ValueError(f"__got 里找不到 {candidates or hex(value)}")
        if values.setdefault(found, value) != value:
            raise ValueError(f"__got[{found}] {names[found]} 对到两个地址")
        return found

    def got_load(address):
        """address 处是 adrp xN + ldr xN；返回本库 __got 槽序号。"""
        slot = adrp_page(word(address), address) + _ldr_imm(word(address + 4))
        if got["vm"] <= slot < got["vm"] + got["size"]:
            return (slot - got["vm"]) // 8
        return slot_for(_pointer(cache, slot), None)

    # __text：读合并 GOT 的 adrp + ldr（第 29 轮实测全是紧跟、同寄存器）；直接跳跳转岛的 b/bl
    for segment in layout:
        for section in segment["sections"]:
            if section["name"] != "__text":
                continue
            for address in range(section["vm"], section["vm"] + section["size"] - 4, 4):
                w = word(address)
                if w & 0x9f000000 == 0x90000000:
                    page, nxt = adrp_page(w, address), word(address + 4)
                    if inside(page) or nxt & 0xffc00000 != 0xf9400000 or nxt & 31 != w & 31 \
                            or (nxt >> 5) & 31 != w & 31 or cache.section_at(page + _ldr_imm(nxt)):
                        continue
                    refs.append(("got", address - base, got_load(address)))
                elif w & 0x7c000000 == 0x14000000:
                    immediate = w & 0x3ffffff
                    target = address + (immediate - (1 << 26) if immediate & (1 << 25) else immediate) * 4
                    if inside(target) or cache.section_at(target):
                        continue
                    function = _island_target(cache, target)
                    candidates = names_at(function)
                    stub = next((stub_names.index(n) for n in candidates if n in stub_names), None)
                    if stub is None:
                        raise ValueError(f"{address:#x}: 跳转目标 {candidates} 没有本库桩")
                    slot_for(function, stub_names[stub])
                    refs.append(("call", address - base, stub))
    # __stubs：adrp x16 + ldr x16 + br x16
    _, stubs = _section(data, "__stubs")
    for i, name in enumerate(stub_names):
        address = stubs["vm"] + i * 12
        slot = adrp_page(word(address), address) + _ldr_imm(word(address + 4))
        index_ = (slot - got["vm"]) // 8 if inside(slot) else slot_for(_pointer(cache, slot), name)
        refs.append(("got", address - base, index_))
    # __objc_stubs：adrp x1 + ldr x1（选择子）+ adrp x16 + ldr x16（objc_msgSend）+ br x16
    _, objc = _section(data, "__objc_stubs")
    for address in range(objc["vm"], objc["vm"] + objc["size"], 32):
        if word(address) & 0x9f00001f != 0x90000001 or word(address + 16) != 0xd61f0200:
            raise ValueError(f"{address:#x}: __objc_stubs 形式不对")
        selref = adrp_page(word(address), address) + _ldr_imm(word(address + 4))
        if not selrefs["vm"] <= selref < selrefs["vm"] + selrefs["size"]:
            raise ValueError(f"{address:#x}: 选择子不在本库 __objc_selrefs")
        refs.append(("selref", address - base, (selref - selrefs["vm"]) // 8))
        refs.append(("got", address + 8 - base, got_load(address + 8)))
    at = got_seg["file"] + got["vm"] - got_seg["vm"]
    for i, value in values.items():
        current = struct.unpack_from("<Q", data, at + i * 8)[0]
        if current and current != value:
            raise ValueError(f"__got[{i}] 已有值 {current:#x}")
        struct.pack_into("<Q", data, at + i * 8, value)
    extracted.write_bytes(data)
    return dict(refs=refs, slots=sorted(values), names=names)


def _apply_got(path, plan):
    """最终库：按记录把 adrp+ldr 指向本库 __got / __objc_selrefs 槽，跳转岛调用改指本库 __stubs。"""
    data = bytearray(path.read_bytes())
    text_seg, _ = _section(data, "__text")
    _, got = _section(data, "__got")
    _, selrefs = _section(data, "__objc_selrefs")
    _, stubs = _section(data, "__stubs")

    def at(address):
        return text_seg["file"] + address - text_seg["vm"]

    def word(address):
        return struct.unpack_from("<I", data, at(address))[0]

    def put(address, value):
        struct.pack_into("<I", data, at(address), value)

    counts = {}
    for kind, offset, i in plan["refs"]:
        address = text_seg["vm"] + offset
        counts[kind] = counts.get(kind, 0) + 1
        if kind == "call":
            target = stubs["vm"] + i * 12
            put(address, (word(address) & 0xfc000000) | (((target - address) >> 2) & 0x3ffffff))
            continue
        slot = (got if kind == "got" else selrefs)["vm"] + i * 8
        _ldr_imm(word(address + 4))
        delta = (slot >> 12) - (address >> 12)
        put(address, 0x90000000 | ((delta & 3) << 29) | (((delta >> 2) & 0x7ffff) << 5) | (word(address) & 31))
        put(address + 4, (word(address + 4) & 0xffc003ff) | (((slot & 0xfff) // 8) << 10))
    path.write_bytes(data)
    return counts, {i: got["vm"] + i * 8 for i in plan["slots"]}


def _rename_binds(path, plan, final):
    """rebuild 按地址反查导出名生成 bind；tvOS 里被合并成同一份代码的函数会拿到别名
    （_dispatch_source_cancel → _dispatch_channel_cancel），而 iOS 缓存里两者是不同函数。
    __got 槽一律改回间接符号表里的原导入名（<redacted> 除外），新 bind 流追加到 LINKEDIT 末尾。"""
    from runtime_libraries import commands, segments, bindings, encode_bindings
    subprocess.run(["codesign", "--remove-signature", str(path)], check=True, capture_output=True)
    data = bytearray(path.read_bytes())
    layout = segments(data)
    dyld = next(p for k, p, _ in commands(data) if k == 0x80000022)
    names = {final[i]: plan["names"][i] for i in final if plan["names"][i] not in (None, "<redacted>")}
    for field in (24, 32):
        others = bindings(data, *struct.unpack_from("<II", data, dyld + field))
        if any(layout[r["segment"]]["vm"] + r["offset"] in names for r in others):
            raise ValueError("__got 槽出现在 weak/lazy bind 里")
    records = bindings(data, *struct.unpack_from("<II", data, dyld + 16))
    renamed = 0
    for record in records:
        name = names.get(layout[record["segment"]]["vm"] + record["offset"])
        if name and record["symbol"] != name.encode():
            record["symbol"] = name.encode()
            renamed += 1
    payload = encode_bindings(records)
    data.extend(bytes((-len(data)) % 8))
    struct.pack_into("<II", data, dyld + 16, len(data), len(payload))
    data.extend(payload)
    link = next(s for s in layout if s["name"] == "__LINKEDIT")
    struct.pack_into("<Q", data, link["command"] + 48, len(data) - link["file"])
    struct.pack_into("<Q", data, link["command"] + 32, (len(data) - link["file"] + 16383) & -16384)
    path.write_bytes(data)
    return renamed


def _check_binds(path, plan, final):
    """引用到的 __got 槽都要有 bind；返回 bind 名与间接符号名不同的槽（导出别名）。"""
    from runtime_libraries import commands, segments, bindings
    data = path.read_bytes()
    layout = segments(data)
    dyld = next(p for k, p, _ in commands(data) if k == 0x80000022)
    bound = {layout[r["segment"]]["vm"] + r["offset"]: r["symbol"].decode()
             for f in (16, 24, 32) for r in bindings(data, *struct.unpack_from("<II", data, dyld + f))}
    missing = [plan["names"][i] for i, slot in final.items() if slot not in bound]
    if missing:
        raise ValueError(f"__got 槽没有生成 bind: {missing[:5]}")
    return {plan["names"][i]: bound[slot] for i, slot in final.items() if bound[slot] != plan["names"][i]}


def _retarget(binary, bundle):
    """LC_BUILD_VERSION 平台 tvOS(3) → iOS(2)：dyld 不把别的平台的 Mach-O 装进 iOS 进程。Info.plist 一并改成 iPhoneOS。"""
    data = bytearray(binary.read_bytes())
    ncmds, = struct.unpack_from("<I", data, 16)
    off, hits = 32, 0
    for _ in range(ncmds):
        cmd, size = struct.unpack_from("<II", data, off)
        if cmd == 0x32:
            if struct.unpack_from("<I", data, off + 8)[0] != 3:
                raise ValueError("AGXMetalA8 LC_BUILD_VERSION 不是 tvOS")
            struct.pack_into("<I", data, off + 8, 2)
            hits += 1
        off += size
    if hits != 1:
        raise ValueError("AGXMetalA8 LC_BUILD_VERSION 数量不对")
    # -[AGXDevice featureProfile] 返回 0x7530（tvOS GPUFamily1）。iOS Metal 的 initLimits/initGPUFamilySupport
    # 只认 iOS 档位（0/1/4…9），0x7530 下 limits 全 0，backboardd 断言 maxColorAttachments > 0（第 31 轮黑屏）。
    # A8 在 iOS 是档位 1（featureProfile:supportsFeatureSet: 里 iOS_GPUFamily2 需要 1，family3 需要 4）。
    old = struct.pack("<II", 0x528EA600, 0xD65F03C0)        # mov w0, #0x7530 ; ret
    if data.count(old) != 1:
        raise ValueError("AGXMetalA8 featureProfile 返回点变化")
    data[data.find(old):data.find(old) + 4] = struct.pack("<I", 0x52800020)   # mov w0, #1
    binary.write_bytes(data)
    info_path = bundle / "Info.plist"
    raw = info_path.read_bytes()
    fmt = plistlib.FMT_BINARY if raw.startswith(b"bplist") else plistlib.FMT_XML
    info = plistlib.loads(raw)
    info.update(CFBundleSupportedPlatforms=["iPhoneOS"], DTPlatformName="iphoneos", UIDeviceFamily=[1])
    info_path.write_bytes(plistlib.dumps(info, fmt=fmt))


# A8 不支持非均匀线程组：AGXA8ComputeContext / AGXA8SampledComputeContext 的
# dispatchThreads:threadsPerThreadgroup: 直接 [NSException raise]（"API is not supported"）。iOS 16 的系统代码默认
# A11+，彩虹壁纸、CMCapture/CMImaging、SceneKit、MPS、WebGL(ANGLE) 等都直接调它。
# 补法：每一维取 ≤ 原线程组大小且整除线程数的最大 t（线程数为 0 时 t=1），改调同类的
# dispatchThreadgroups:(threads/t) threadsPerThreadgroup:t。网格与原来逐线程相同（不多派、不越界），
# 只有依赖固定线程组大小的核函数会受影响（那类核函数本来就用 dispatchThreadgroups）。
# 代码放进 Mach-O 头后的零填充（在 __TEXT 内、可执行，签名覆盖）。
NONUNIFORM = (   # (dispatchThreads 桩, 同类 dispatchThreadgroups 实现)
    (0xaf974, 0xaf8b8),   # AGXA8ComputeContext
    (0xb23c8, 0xb2298),   # AGXA8SampledComputeContext
)
NONUNIFORM_STUB = bytes.fromhex("fd7bbfa9fd030091")      # stp x29, x30, [sp, #-0x10]! ; mov x29, sp
NONUNIFORM_CAVE = 0x2000
NONUNIFORM_SOURCE = """
.text
.p2align 2
.globl _common
_common:
    stp x29, x30, [sp, #-0x40]!
    mov x29, sp
    mov x9, #0
1:  ldr x10, [x2, x9, lsl #3]
    ldr x11, [x3, x9, lsl #3]
    cmp x11, x10
    csel x11, x10, x11, hi
    cbnz x11, 2f
    mov x11, #1
2:  udiv x12, x10, x11
    msub x13, x12, x11, x10
    cbz x13, 3f
    sub x11, x11, #1
    b 2b
3:  add x14, sp, #0x10
    str x12, [x14, x9, lsl #3]
    add x14, sp, #0x28
    str x11, [x14, x9, lsl #3]
    add x9, x9, #1
    cmp x9, #3
    b.lo 1b
    add x2, sp, #0x10
    add x3, sp, #0x28
    blr x16
    ldp x29, x30, [sp], #0x40
    ret
"""


def _nonuniform(binary):
    from core.assembly import assemble
    data = bytearray(binary.read_bytes())
    end = 32 + struct.unpack_from("<I", data, 20)[0]
    src = WORK / "nonuniform.S"
    src.write_text(NONUNIFORM_SOURCE)
    code, _ = assemble(src, WORK / "nonuniform.o")
    if end > NONUNIFORM_CAVE or any(data[NONUNIFORM_CAVE:NONUNIFORM_CAVE + len(code)]):
        raise ValueError("AGXMetalA8 头后零填充不够放 dispatchThreads 补丁")
    data[NONUNIFORM_CAVE:NONUNIFORM_CAVE + len(code)] = code
    for stub, impl in NONUNIFORM:
        if data[stub:stub + 8] != NONUNIFORM_STUB or data[impl:impl + 4] not in (
                bytes.fromhex("ff8301d1"), bytes.fromhex("ff8302d1")):        # sub sp, sp, #0x60 / #0xa0
            raise ValueError(f"AGXMetalA8 dispatch 方法 {stub:#x}/{impl:#x} 变了")
        delta = impl - stub                                                  # adr x16, impl
        adr = 0x10000010 | ((delta & 3) << 29) | (((delta >> 2) & 0x7ffff) << 5)
        b = 0x14000000 | (((NONUNIFORM_CAVE - (stub + 4)) >> 2) & 0x3ffffff)
        struct.pack_into("<II", data, stub, adr, b)
    binary.write_bytes(data)
    return dict(cave=hex(NONUNIFORM_CAVE), size=len(code), methods=[hex(s) for s, _ in NONUNIFORM])


def _sign(path):
    subprocess.run(["codesign", "-s", "-", "-f", "--pagesize", "4096", "--digest-algorithm=sha256", str(path)],
                   check=True, capture_output=True)
    info = subprocess.run(["codesign", "-dvvv", str(path)], capture_output=True, text=True).stderr
    return re.search(r"CDHash=([0-9a-f]{40})", info).group(1)


def build(tv_root):
    from patches.lib.dsc_derive.toolchain import setup
    setup()
    from patches.lib.dsc_derive import derive
    from patches.lib.dsc_derive.cache import CacheIndex

    tv = Path(tv_root)
    shutil.rmtree(WORK, ignore_errors=True)
    WORK.mkdir(parents=True)
    tool = _extractor(WORK)
    with CacheIndex(tv / CACHE) as source, CacheIndex(IOS_CACHE) as target:
        missing = [l["path"] for l in source.images[LIBRARY].loads if l["path"] not in target.images]
        if missing:
            raise ValueError(f"iOS cache 缺依赖: {missing}")
        extracted = derive.extract(tv / CACHE, tool, LIBRARY, WORK / "extracted")
        plan = _plan_got(extracted, source)
        entry = derive.build_one(LIBRARY, extracted, WORK / "libraries", WORK, source, target,
                                 derive.Resolver(source))
    bundle = WORK / "bundle" / BUNDLE
    shutil.copytree(tv / BUNDLE, bundle, ignore=shutil.ignore_patterns("_CodeSignature"))
    binary = bundle / "AGXMetalA8"
    shutil.copy2(WORK / "libraries" / LIBRARY.lstrip("/"), binary)
    _retarget(binary, bundle)
    counts, final = _apply_got(binary, plan)
    counts["renamed_binds"] = _rename_binds(binary, plan, final)
    aliases = _check_binds(binary, plan, final)
    counts["nonuniform"] = _nonuniform(binary)
    os.chmod(binary, 0o755)
    cdhash = _sign(binary)
    gl_cdhash = _build_gl(tv)
    (OUT / "agx.cdhashes").write_text(cdhash + "\n" + gl_cdhash + "\n")
    return dict(cdhash=cdhash, gl_cdhash=gl_cdhash, repaired=counts, got_slots=len(final), aliases=aliases,
                bindings=entry.get("binding_records"))


def _build_gl(tv):
    bundle = WORK / "bundle" / GL_BUNDLE
    shutil.copytree(tv / GL_BUNDLE, bundle, ignore=shutil.ignore_patterns("_CodeSignature"))
    binary = bundle / "AGXGLDriver"
    data = bytearray(binary.read_bytes())
    ncmds, = struct.unpack_from("<I", data, 16)
    off, hits = 32, 0
    for _ in range(ncmds):
        cmd, size = struct.unpack_from("<II", data, off)
        if cmd == 0x32:
            if struct.unpack_from("<I", data, off + 8)[0] != 3:
                raise ValueError("AGXGLDriver LC_BUILD_VERSION 不是 tvOS")
            struct.pack_into("<I", data, off + 8, 2)
            hits += 1
        off += size
    if hits != 1:
        raise ValueError("AGXGLDriver LC_BUILD_VERSION 数量不对")
    binary.write_bytes(data)
    info_path = bundle / "Info.plist"
    raw = info_path.read_bytes()
    fmt = plistlib.FMT_BINARY if raw.startswith(b"bplist") else plistlib.FMT_XML
    info = plistlib.loads(raw)
    info.update(CFBundleSupportedPlatforms=["iPhoneOS"], DTPlatformName="iphoneos", UIDeviceFamily=[1])
    info_path.write_bytes(plistlib.dumps(info, fmt=fmt))
    subprocess.run(["codesign", "--remove-signature", str(binary)], check=True, capture_output=True)
    os.chmod(binary, 0o755)
    return _sign(binary)


def deploy(rd, mnt):
    bundle = WORK / "bundle" / BUNDLE
    dest = f"{mnt}/{BUNDLE}"
    rd.sh(f"rm -rf {dest} {dest}.off && mkdir -p {dest}")
    for path in sorted(bundle.iterdir()):
        rd.deploy_path(str(path), f"{dest}/{path.name}")
    rd.sh(f"/usr/sbin/chown -R 0:0 {dest} && chmod 755 {dest}")
    put(rd, bundle / "AGXMetalA8", f"{dest}/AGXMetalA8")
    deploy_gl(rd, mnt)


def deploy_gl(rd, mnt):
    bundle = WORK / "bundle" / GL_BUNDLE
    dest = f"{mnt}/{GL_BUNDLE}"
    rd.sh(f"rm -rf {dest} && mkdir -p {dest}")
    put(rd, bundle / "Info.plist", f"{dest}/Info.plist", 0o644)
    put(rd, bundle / "AGXGLDriver", f"{dest}/AGXGLDriver")
    rd.sh(f"/usr/sbin/chown -R 0:0 {dest} && chmod 755 {dest}")
