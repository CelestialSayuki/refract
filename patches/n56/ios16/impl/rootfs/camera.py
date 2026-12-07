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
import re
import shutil
import struct
import subprocess
from pathlib import Path

from patches.n56.ios16.impl.rootfs.common import OUT, REPO, put, rootfs, system_a

IPAD15 = REPO / "ipsw/iPad_64bit_TouchID_15.8.8_19H422_Restore.ipsw"
IPAD15_ROOTFS = "098-68727-067.dmg"
IOS_CACHE = REPO / "ipsw/cache/derived/ios16-20H392/dyld4k/dyld_shared_cache_arm64"
LIBRARY = "/System/Library/MediaCapture/H6ISP.mediacapture"
ADC = "System/Library/PrivateFrameworks/H6ISPServices.framework/adc-athena.bin.gz"
CONFIG = "System/Library/PrivateFrameworks/CMCapture.framework/N56"
NATIVE = "System/Library/Frameworks/MediaToolbox.framework/N56"     # N56 12 SystemA（s1）
WORK = OUT / "camera"


def _source_cache():
    return rootfs(IPAD15, IPAD15_ROOTFS) / "System/Library/Caches/com.apple.dyld/dyld_shared_cache_arm64"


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
CODE = {SIS: (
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


def _local(path):
    return WORK / Path(path).name


def build_plugin():
    from patches.n56.shared.impl.rootfs.companion.toolchain import setup
    setup()
    from patches.n56.shared.impl.rootfs.cache_derive import derive
    from patches.n56.shared.impl.rootfs.cache_derive.cache import CacheIndex
    import functools
    import runtime_libraries

    shutil.rmtree(WORK / "plugin", ignore_errors=True)
    (WORK / "plugin").mkdir(parents=True)
    tool = derive.extractor(WORK / "plugin")
    # 15 → 16 跨版本：非导出指针按最近导出符号绑定（C++ typeinfo 虚表 +0x10 等）
    original_rebuild = getattr(runtime_libraries.rebuild, "func", runtime_libraries.rebuild)
    results = {}
    try:
        source_cache = _source_cache()
        with CacheIndex(source_cache) as source, CacheIndex(IOS_CACHE) as target:
            for path, skip in LIBRARIES:
                missing = [l["path"] for l in source.images[path].loads if l["path"] not in target.images]
                if missing:
                    raise ValueError(f"{path}: 16 cache 缺依赖 {missing}")
                runtime_libraries.rebuild = functools.partial(original_rebuild, skip_sections=skip,
                                                              nearest_export=True)
                extracted = derive.extract(source_cache, tool, path, WORK / "plugin" / "extracted")
                entry = derive.build_one(path, extracted, WORK / "plugin" / "libraries", WORK / "plugin",
                                         source, target, derive.Resolver(source))
                binary = _local(path)
                shutil.copy2(WORK / "plugin" / "libraries" / path.lstrip("/"), binary)
                binary.chmod(0o755)
                _fix(path, binary)
                results[path] = dict(cdhash=_sign(binary), bindings=entry.get("binding_records"),
                                     branches=entry.get("branches"), unresolved=entry["runtime"]["unresolved"])
    finally:
        runtime_libraries.rebuild = original_rebuild
    (OUT / "camera.cdhashes").write_text("".join(r["cdhash"] + "\n" for r in results.values()))
    return results


def build_config(ctx):
    """原生能力表（SystemA）→ CMCapture.framework/<model>；adc-athena 与 15 J96 / 12 逐字节相同，取自 iPad 15 rootfs。"""
    from core.native_device import native_device
    from patches.n56.shared.impl.rootfs.camera_config import FILENAMES, convert
    model = native_device(ctx).model
    local = WORK / "config" / model
    local.mkdir(parents=True, exist_ok=True)
    native = {name: system_a(ctx, f"{NATIVE.replace('N56', model)}/{name}") for name in FILENAMES}
    (local / FILENAMES[0]).write_bytes(convert(native[FILENAMES[0]]))
    (local / FILENAMES[1]).write_bytes(native[FILENAMES[1]])
    (local / "adc-athena.bin.gz").write_bytes((rootfs(IPAD15, IPAD15_ROOTFS) / ADC).read_bytes())
    return local, CONFIG.replace("N56", model)


def deploy(ctx, rd, mnt):
    local, config_dir = build_config(ctx)
    for path, _ in LIBRARIES:
        put(rd, _local(path), f"{mnt}{path}")
    put(rd, local / "adc-athena.bin.gz", f"{mnt}/{ADC}", 0o644)
    for name in ("AVCaptureSession.plist", "CameraSetup.plist"):
        put(rd, local / name, f"{mnt}/{config_dir}/{name}", 0o644)
