"""N56 相机用户态：15 的 H6ISP 插件 + N56 原生能力表进 System16。

8 Plus 16.7.16 的 cache 只有 H10ISP.mediacapture（A11）。16 的 CMCapture（332.1）仍保留 A8 路径：
BWFigCaptureDeviceVendor 找到 AppleH6CamIn 服务就 dlopen /System/Library/MediaCapture/H6ISP.mediacapture
并取 H6ISPCaptureDeviceCreate（字符串与 15 的 CMCapture 191.7.1 相同）。插件接口两边一致：
  FigCaptureStream 类表 v2（Start/Stop/AddAttachmentsToSampleBuffer）、ISPProcessingSession 类表 v1
  （Prepare/ProcessBuffer/CompleteBuffers）与 16 H10ISP 完全同构；设备类表 H6 是 v1（只有
  ProcessingSessionCreate），16 H10 是 v3（多了 RequestStreams 等），版本号由 CMBase 派生对象带着。
  H6ISP 从 CMCapture 导入的 535 个符号 16 全有（多数挪进 CMCaptureCore，CMCapture 以 LC_REEXPORT 带出）。
ISP 固件编在插件 __DATA 里（0xae8d0），镜头校准表 adc-athena.bin.gz 按路径读
/System/Library/PrivateFrameworks/H6ISPServices.framework/adc-athena.bin.gz（16 的这个框架目录还在，只剩 Info.plist）。

插件：J96 19H422 cache 里的 H6ISP 用 15 的 companion 派生流程（derive.build_one）变成独立 dylib，
目标 cache 是 20H392 的 dyld4k（15 的 cache 没有合并 GOT，不需要 agx 那套 GOT 修复），按 4K 页重签，
cdhash 写 rootfs/camera.cdhashes。
HDR / SIS 拍照处理器同法搬：16 CMCapture 仍按名字 "HDR"/"SIS" 调 MediaToolbox
FigSampleBufferProcessorCreateForCustom → dlopen /System/Library/VideoProcessors/<名>.videoprocessor 取
FigSampleBufferProcessorCreateFor<名>；8 Plus 的 cache 没有这两个（A11 不用），缺了 BWHDRNode 拿到空处理器
直接解引用（mediaserverd SIGSEGV @0x8）。15 J96 的这两个依赖 16 全有。
能力表：同 15（rootfs.camera_config.convert：N56 12 原生 MediaToolbox/N56 的表，只补 hasAutoFocus），
放 CMCapture.framework/N56/。16 新增的键（hasFlash/hasTorch 等）N56 原表里本来就有或可缺省。
AVGestalt 机型表见 rootfs/avgestalt（dyld cache 补丁）。内核侧见 kc/port_camera。
"""
import hashlib
import re
import shutil
import struct
import subprocess
from pathlib import Path

from core.patch import Patch
from patches.shared.impl.model import all_models
from patches.system.ios16.impl.rootfs.common import device_model, put, source as userland, system, system_a
from patches.system.ios16.impl.rootfs.activation import _add_library

LIBRARY = "/System/Library/MediaCapture/H6ISP.mediacapture"
STUB = "/usr/lib/libh6camfix.dylib"  # 补 16 缓存里缺的两个 flat-namespace 符号
ADC = "System/Library/PrivateFrameworks/H6ISPServices.framework/adc-athena.bin.gz"
CONFIG = "System/Library/PrivateFrameworks/CMCapture.framework/N56"
NATIVE = "System/Library/Frameworks/MediaToolbox.framework/N56"     # N56 12 SystemA（s1）

# 机型相关的能力表目录：iPhone 6 的原生表在 MediaToolbox/CMCapture 的 N61 子目录下
# （N61 无 OIS，能力位与 N56 不同，必须用自己机型的原生表，不能套 N56 的）。
CONFIG_BY_MODEL = {m: CONFIG.replace("/N56", "/" + m) for m in all_models()}
NATIVE_BY_MODEL = {m: NATIVE.replace("/N56", "/" + m) for m in all_models()}


def _paths(model):
    """该机型的（目标能力表目录, 原生能力表目录）。"""
    if model not in CONFIG_BY_MODEL:
        raise ValueError(f"camera: 机型 {model} 的能力表目录未适配")
    return CONFIG_BY_MODEL[model], NATIVE_BY_MODEL[model]


def _sign(path):
    subprocess.run(["codesign", "-s", "-", "-f", "--pagesize", "4096", "--digest-algorithm=sha256", str(path)],
                   check=True, capture_output=True)
    info = subprocess.run(["codesign", "-d", "-vvvvv", str(path)], capture_output=True, text=True).stderr
    if "Page size=4096" not in info:
        raise ValueError("H6ISP 没有按 4K 页签名")
    return re.search(r"CDHash=([0-9a-f]{40})", info).group(1)


SIS = "/System/Library/VideoProcessors/SIS.videoprocessor"
# (库路径, 跳过指针猜测的节)：H6ISP 的 __DATA,__data 是 ISP 固件，里面像缓存地址的字不是指针
LIBRARIES = (
    (LIBRARY, {("__DATA", "__data")}),
    ("/System/Library/VideoProcessors/HDR.videoprocessor", set()),
    (SIS, set()),
)
# SIS 从 CMCaptureCore 导入的 3 个 CFString 键 16 已删（15 值 "VideoStabilizationUseOpenGLES3"、
# "DeprecatedProperty2Output"、"DeprecatedProperty2Flag"），16 里也没人再往字典里写它们。
# 只有两处读取（帧 metadata 查 Property1、传感器字典 objectForKey: 后 boolValue），都是"有才用"。
# 导入标成弱引用（缺了填 0，不挡加载），读取处直接给出"键不存在"的结果，不再解引用这些槽。
WEAK = {SIS: (b"_kFigCaptureSensorIDDictionaryKey_VideoStabilizationUseOpenGLES3",
              b"_kFigSampleBufferProcessorMetadata_Property1", b"_kFigSampleBufferProcessorMetadata_Property2")}
# 元数据类缓冲池（META / FACE / STILLMETA）按 'yuvf' 宽 (固件元数据大小 S>>4)+1、高 8 建（12 同式，12/15/16 内核都按 64 字节对齐分配）。
# 实测（前置 S=11328）：数据区 11776 时固件不写元数据头（帧号、段表全 0，后面的段数据照写），12288 及以上头正常；
# 固件实际只写到 0x2c0d。门槛落在 roundup(S, 4K)=12288，疑固件按 4K 页核缓冲（dart-isp 页 4K）。后置 S=42048 原缓冲 42496 同样不够。
# 头缺失时前置每帧被当成帧号不连续丢弃，后置 AdaptiveLensShading 读空段表崩溃。宽度从 +1 改成 +0x400（多 2K/行 × 8 行 = 16K），
# 对所有池都远超门槛。
_META_WIDTH = (0x11000503, 0x11100103)   # add w3, w8, #0x1 → add w3, w8, #0x400
# 建池不用 superbuffer：插件给 META/STILLMETA/FACE/RAW 池设 kIOSurfaceAllocateFromSuperbuffer（会话编号）。
# 15 的 IOSurface 在连续 superbuffer 里切连续子区间；16 改成按页块从页池拼、用 IOMultiMemoryDescriptor
# 组成（IOSurface 0x…72644c）。15 版相机驱动映射缓冲时 genIOVMSegments 只取 1 段、不核长度（驱动 0x…b4f0c），
# 页池碎片化后（快速开关系统相机）固件按整块长度从第一段往后写，越界写进相邻 DVA 的别的缓冲：
# 元数据头被另一帧元数据的 OIS 采样段覆盖 → GenerateAndAttach / ProcessFrameMetadata 读乱偏移，mediaserverd 崩溃。
# H6ISPCreateCVBufferPool 0x338b4 `cbz w25` 改成无条件跳过设置该键，每块缓冲单独分配（单段，驱动能正确映射）。
_NO_SUPERBUFFER = ((0x338b4, 0x340001d9, 0x1400000e),)
CODE = {LIBRARY: tuple((offset, *_META_WIDTH) for offset in (
    0x4ea0,     # SetFaceDetectionEnabled：FACE
    0x19b80,    # ActivateStillImageOutputInFrameReceiver：STILLMETA
    0x19fc0,    # ActivateStillImageIntermediateTapOutputInFrameReceiver：STILLMETA
    0x31390,    # H6ISPFrameReceiverRTThreadStart：META
    0x31404,    # H6ISPFrameReceiverRTThreadStart：FACE
)) + _NO_SUPERBUFFER, SIS: (
    (0x3524, 0xf9400101, 0xd2800001),    # ldr x1,[x8]（Property1 槽）→ mov x1,#0
    (0x352c, 0x9400459a, 0xd2800000),    # bl CFDictionaryGetValue → mov x0,#0，随后 cbz 走"没有"分支
    (0x132b4, 0xf9400102, 0xd2800002),   # ldr x2,[x8]（UseOpenGLES3 槽）→ mov x2,#0
    (0x132c0, 0x940007d0, 0xd2800000),   # bl objc_msgSend(objectForKey:) → mov x0,#0，boolValue 得 NO
)}


def _uleb(data, i):
    value = shift = 0
    while True:
        byte = data[i]
        i += 1
        value |= (byte & 0x7f) << shift
        shift += 7
        if byte < 0x80:
            return value, i


def _weak_imports(data, names):
    """LC_DYLD_INFO_ONLY 的 bind 流里给这些符号的 SET_SYMBOL_TRAILING_FLAGS_IMM 置 WEAK_IMPORT。"""
    ncmds = struct.unpack_from("<I", data, 16)[0]
    at = 32
    for _ in range(ncmds):
        cmd, size = struct.unpack_from("<II", data, at)
        if cmd == 0x80000022:
            bind_off, bind_size = struct.unpack_from("<II", data, at + 16)
            break
        at += size
    else:
        raise ValueError("没有 LC_DYLD_INFO_ONLY")
    i, end, found = bind_off, bind_off + bind_size, set()
    while i < end:
        op = data[i] & 0xf0
        start = i
        i += 1
        if op == 0x40:
            name = bytes(data[i:data.index(0, i)])
            i += len(name) + 1
            if name in names:
                data[start] |= 1
                found.add(name)
        elif op in (0x20, 0x70, 0x80, 0xa0):         # 单个 uleb 操作数
            _, i = _uleb(data, i)
        elif op == 0x60:                             # sleb
            _, i = _uleb(data, i)
        elif op == 0xc0:                             # 两个 uleb
            _, i = _uleb(data, i)
            _, i = _uleb(data, i)
        elif op not in (0x00, 0x10, 0x30, 0x50, 0x90, 0xb0):
            raise ValueError(f"bind 操作码 {data[start]:#x} @ {start:#x}")
    if found != set(names):
        raise ValueError(f"没找到导入: {set(names) - found}")


def _fix(path, binary):
    data = bytearray(binary.read_bytes())
    if path in WEAK:
        _weak_imports(data, WEAK[path])
    for offset, old, new in CODE.get(path, ()):
        if struct.unpack_from("<I", data, offset)[0] != old:
            raise ValueError(f"{path} {offset:#x}: 指令不是 {old:#x}")
        struct.pack_into("<I", data, offset, new)
    binary.write_bytes(data)


def _local(src, path):
    return src.out / "camera" / Path(path).name


def build_stub(src):
    """libh6camfix.dylib：15 的 H6ISP 有两个 flat-namespace 绑定在 16 缓存里没有符号
    （_CPLMasterImportSourceFromPHAssetImportSource、_$s10Foundation4DateV7NewsUI2E10startOfDay3forAcA8CalendarV_tF），
    dlopen 报 symbol not found；桩函数返回 0，实测这两条路径不会被调到。"""
    stub = _local(src, STUB)
    stub.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["xcrun", "--sdk", "iphoneos", "clang", "-arch", "arm64",
                    "-miphoneos-version-min=16.0", "-Os", "-dynamiclib",
                    "-install_name", STUB, "-compatibility_version", "1.0",
                    "-current_version", "1.0",
                    str(Path(__file__).with_name("h6camfix.c")), "-o", str(stub)], check=True)
    return stub


def build_plugin(src, pad):
    """pad：iPad mini 4 15.8.8 的系统卷。"""
    from patches.lib.userland.dsc_derive.toolchain import setup
    setup()
    from patches.lib.userland.dsc_derive import derive
    from patches.lib.userland.dsc_derive.cache import CacheIndex
    import functools
    import runtime_libraries

    work = src.out / "camera/plugin"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    tool = derive.extractor(work)
    # 15 → 16 跨版本：非导出指针按最近导出符号绑定（C++ typeinfo 虚表 +0x10 等）
    original_rebuild = getattr(runtime_libraries.rebuild, "func", runtime_libraries.rebuild)
    results = {}
    try:
        source_cache = pad / "System/Library/Caches/com.apple.dyld/dyld_shared_cache_arm64"
        with CacheIndex(source_cache) as source, CacheIndex(src.shared_cache) as target:
            for path, skip in LIBRARIES:
                missing = [l["path"] for l in source.images[path].loads if l["path"] not in target.images]
                if missing:
                    raise ValueError(f"{path}: 16 cache 缺依赖 {missing}")
                runtime_libraries.rebuild = functools.partial(original_rebuild, skip_sections=skip,
                                                              nearest_export=True)
                extracted = derive.extract(source_cache, tool, path, work / "extracted")
                entry = derive.build_one(path, extracted, work / "libraries", work,
                                         source, target, derive.Resolver(source))
                binary = _local(src, path)
                shutil.copy2(work / "libraries" / path.lstrip("/"), binary)
                binary.chmod(0o755)
                _fix(path, binary)
                if path == LIBRARY:
                    data = bytearray(binary.read_bytes())
                    _add_library(data, STUB.lstrip("/"))
                    binary.write_bytes(data)
                results[path] = dict(cdhash=_sign(binary), bindings=entry.get("binding_records"),
                                     branches=entry.get("branches"), unresolved=entry["runtime"]["unresolved"])
    finally:
        runtime_libraries.rebuild = original_rebuild
    stub = _sign(build_stub(src))
    (src.out / "camera.cdhashes").write_text(
        "".join(r["cdhash"] + "\n" for r in results.values()) + stub + "\n")
    return results


def build_config(ctx, model, src, pad):
    """本机原生能力表（SystemA）→ CMCapture.framework/<机型>；adc-athena 与 15 J96 / 12 N56 逐字节相同，取自 iPad 15 rootfs。"""
    from patches.shared.impl.rootfs.camera_config import FILENAMES, convert
    _, native_dir = _paths(model)
    local = src.out / "camera/config"
    local.mkdir(parents=True, exist_ok=True)
    native = {name: system_a(ctx, f"{native_dir}/{name}") for name in FILENAMES}
    (local / FILENAMES[0]).write_bytes(convert(native[FILENAMES[0]]))
    (local / FILENAMES[1]).write_bytes(native[FILENAMES[1]])
    (local / "adc-athena.bin.gz").write_bytes((pad / ADC).read_bytes())
    return local


def deploy(ctx, rd, mnt, model, src, pad):
    config_dir, _ = _paths(model)
    local = build_config(ctx, model, src, pad)
    for path, _ in LIBRARIES:
        put(rd, _local(src, path), f"{mnt}{path}")
    put(rd, _local(src, STUB), f"{mnt}{STUB}")
    put(rd, local / "adc-athena.bin.gz", f"{mnt}/{ADC}", 0o644)
    for name in ("AVCaptureSession.plist", "CameraSetup.plist"):
        put(rd, local / name, f"{mnt}/{config_dir}/{name}", 0o644)


class Camera(Patch):
    id = "rootfs.camera"
    layer = "rootfs"
    role = "overlay"
    feature = "core"
    requires = ("rootfs.base_stream",)
    after = ("rootfs.dyld_cache",)
    note = "15 H6ISP/HDR/SIS 插件 + N56 能力表"
    # 能力表目录按机型不同（N56/N61），改了路径配置断点就失效，补丁自动重做。
    checkpoint_version = hashlib.sha256(
        repr(sorted(CONFIG_BY_MODEL.items()) +
             sorted(NATIVE_BY_MODEL.items())).encode()).hexdigest()[:16]

    def apply(self, ctx, art=None):
        model, src, pad = device_model(ctx), userland(ctx), Path(ctx.mount_rootfs("j96"))
        ctx.patch_reports[self.id] = build_plugin(src, pad)
        deploy(ctx, ctx.ssh, system(ctx), model, src, pad)
