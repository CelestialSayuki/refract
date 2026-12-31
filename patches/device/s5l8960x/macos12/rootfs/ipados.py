"""从原机 iOS 12.5.8（J85、J86）与 iPadOS 15.8.8（J96）搬到 macOS 12.6 系统卷的用户态部件：
- A7 显卡驱动 AGXMetalA7、编译器 AGXCompilerCo12（+ AGXCompilerReal / libLL12）与 iPadOS 15 MTLCompiler 工具链；
- 触摸屏插件（MultitouchHID.plugin）、trackpadd、mtmergeprops 与本机的 mtprops；
- driverkitd 与只做查询的 kernelmanagerd；
- BlueTool（关 UART 睡眠）与 bluetoothd 串口包装、wifiFirmwareLoaderLegacy；
- 停掉后台重负载服务（mediaanalysisd、photoanalysisd、SoftwareUpdate、FindMy、Siri、Tips 等）以适配 1 GB 内存。
"""
import os
import plistlib
import shutil
import struct
import subprocess
from pathlib import Path

from core import log
from patches.device.s5l8960x.ios14.rootfs import agx as agx14
from patches.device.s5l8960x.ios15.rootfs import agx as agx15
from patches.device.s5l8960x.rootfs.agx import driver
from patches.lib.model import device_model, hw
from patches.lib.userland import arm64e
from patches.system.macos12.rootfs import ios_binary, kernelmanagerd, layer, userland
from patches.system.macos12.rootfs.ipados import MTLCOMPILER_31001, TOOLCHAIN_DIR

HERE = Path(__file__).parent
TOUCH = Path(ios_binary.__file__).parent / "touch"
SNAP_RADIUS = "-DREFRACT_SNAP_RADIUS=14"           # 屏幕小，默认的 8 pt 不够，上机取 14
IOS_CACHE = "System/Library/Caches/com.apple.dyld/dyld_shared_cache_arm64"
MAC_CACHE = "System/Library/dyld/dyld_shared_cache_arm64e"

CLANG_A7 = ["clang", "-arch", "arm64", "-mcpu=apple-a7", "-mmacosx-version-min=12.0", "-O2"]

# iPadOS 15.8.8 MTLCompiler + GPUCompiler + libLLVM 工具链
_GPUC = "/System/Library/PrivateFrameworks/GPUCompiler.framework/Libraries/"
IOS15_TOOLCHAIN = (
    "/usr/lib/libLLVM.dylib",
    "/usr/lib/libllvm-flatbuffers.dylib",
    "/System/Library/PrivateFrameworks/MTLCompiler.framework/libMTLCompilerHelper.dylib",
    "/System/Library/PrivateFrameworks/MTLCompiler.framework/MTLCompiler",
    *(_GPUC + n for n in ("libGPUCompiler.dylib", "libGPUCompilerImpl.dylib", "libGPUCompilerImplLazy.dylib",
                          "libComposeFilters.dylib", "libGPUCompilerUtils.dylib", "libmetal_timestamp.dylib")),
)
PLACE15 = {p: f"{TOOLCHAIN_DIR}/{p.rsplit('/', 1)[1]}" for p in IOS15_TOOLCHAIN}
METAL_CLANG = "System/Library/PrivateFrameworks/GPUCompiler.framework/Libraries/lib/clang"
MTLCOMPILER_LIBDIR = (_GPUC.encode() + b"\0", TOOLCHAIN_DIR.encode() + b"/\0")
MTLCOMPILER_WORDS = {
    0x46e8: (struct.pack("<I", 0x54000721), struct.pack("<I", 0xD503201F)),   # b.ne → nop (放行 macosx AIR 三元组)
    0xa9dc: (struct.pack("<I", 0x52800026), struct.pack("<I", 0x52800006)),   # mov w6, #1 → #0
}
COMPILER_SERVICE = "System/Library/Frameworks/Metal.framework/Versions/A/XPCServices/MTLCompilerService.xpc"
COMPILER_SERVICE_EXE = f"{COMPILER_SERVICE}/Contents/MacOS/MTLCompilerService"

# A7 12.5.8 显卡驱动与 3902 编译器
DRIVER = "System/Library/Extensions/AGXMetalA7.bundle"
CORE = "System/Library/PrivateFrameworks/AGXCompilerCore.framework"
CORE12 = "System/Library/PrivateFrameworks/AGXCompilerCo12.framework"
LLVM, LLVM12 = "usr/lib/libLLVM.dylib", "usr/lib/libLL12.dylib"
SHIM_PATH = f"{CORE12}/AGXCompilerCo12"
REAL_PATH = f"{CORE12}/AGXCompilerReal"
AGX_SHIM = f"/{DRIVER}/refract-agx-shim.dylib"
RENAMES12 = (
    (f"/{CORE}/AGXCompilerCore".encode(), f"/{SHIM_PATH}".encode()),
    (f"/{LLVM}".encode(), f"/{LLVM12}".encode()),
)

# AGXMetalA7 直发 iOS 选择子（+0x1000 走 iogpu_compat.c IOGPU_A7 直通：0x9、0xb、0xc）
SELECTOR_BIAS = 0x1000
AGX_A7_SELECTORS = {
    0x14890: (0x321e07e1, 0xc),    # orr w1, wzr, #0xc → movz w1, #0x100c
    0x15168: (0x52800121, 0x9),
    **{at: (0x52800161, 0xb) for at in (
        0x16964, 0x16988, 0x169b8, 0x169e0, 0x16a08, 0x16abc, 0x16adc,
        0x1c390, 0x1c7cc, 0x1caa0, 0x1d3f8, 0x1d988, 0x1dba8, 0x1dbc8,
        0x1dc00, 0x1dfc8, 0x1e1ac, 0x1e1e8, 0x1e210, 0x1e254, 0x1e4b0, 0x30604,
    )},
}

# 触摸 / 蓝牙 / Wi-Fi / driverkitd
MT_PLUGIN = "System/Library/Extensions/AppleMultitouchSPI.kext/PlugIns/MultitouchHID.plugin"
MT_MAC_PLUGIN = "System/Library/Extensions/AppleMultitouchDriver.kext/Contents/PlugIns/MultitouchHID.plugin"
MT_PROXY_FACTORY = "5F1C2E7A-3B4D-4E8F-9A10-2B3C4D5E6F70"
MT_FIRMWARE = "usr/share/firmware/multitouch"
MT_MERGE_DAEMON = "System/Library/LaunchDaemons/com.apple.mtmergeprops.plist"
DRIVERKIT_DAEMON = "System/Library/LaunchDaemons/com.apple.driverkitd.plist"
HIDLIB_LINK = ("System/Library/Extensions/IOHIDFamily.kext/PlugIns", "Contents/PlugIns")

TRACKPAD_DAEMON = "usr/libexec/refract-trackpadd"
TRACKPAD_PLIST = "System/Library/LaunchDaemons/com.refract.trackpadd.plist"
TRACKPAD_PLIST_DATA = dict(Label="com.refract.trackpadd", RunAtLoad=True, KeepAlive=True,
                           ProgramArguments=[f"/{TRACKPAD_DAEMON}"])
# Magic Trackpad 2 needs one request per connection. Let launchd watch for it.
TRACKPAD_ON_DEMAND = dict(
    Label="com.refract.trackpadd", ProgramArguments=[f"/{TRACKPAD_DAEMON}"], ThrottleInterval=2,
    LaunchEvents={"com.apple.iokit.matching": {
        "MagicTrackpad2": dict(IOProviderClass="AppleMultitouchDevice", IOMatchLaunchStream=True,
                               IOPropertyMatch=dict(Transport="Bluetooth", VendorID=0x4c, ProductID=0x265)),
        # Match the IOHIDManager criteria in trackpadd.c for third-party trackpads.
        "TouchPad": dict(IOProviderClass="IOHIDDevice", IOMatchLaunchStream=True, DeviceUsagePage=13, DeviceUsage=5),
    }},
)
TRACKPAD_ENTITLEMENTS = {
    "com.apple.developer.hid.virtual.device": True,
    "com.apple.hid.manager.user-access-device": True,
    "com.apple.hid.manager.user-access-keyboard": True,
    "com.apple.hid.manager.user-access-protected": True,
    "com.apple.hid.manager.user-access-privileged": True,
    "com.apple.private.tcc.allow": ["kTCCServiceListenEvent"],
}

BT_DAEMON = "System/Library/LaunchDaemons/com.apple.bluetoothd.plist"
BT_TRANSPORT = "H4:POSIX"
BT_SLEEP = (b"bcm -s 0x01,0x00,0x00,0x01,0x01,0x00,0x01,0x00,0x00,0x00,0x00,0x01",
            b"bcm -s 0x00,0x00,0x00,0x01,0x01,0x00,0x01,0x00,0x00,0x00,0x00,0x01")
BT_STACK = "Library/Preferences/com.apple.BTStack.plist"
BT_BAUD = "115200"
BT_SANDBOX = "usr/share/sandbox/bluetoothd.sb"
BT_SANDBOX_RULE = '\n(allow file-read* file-write-data file-ioctl\n(literal "/dev/uart.bluetooth"))\n'
BT_WRAPPER = ('i=0; while [ ! -c /dev/uart.bluetooth ] && [ $i -lt 3 ]; do /bin/sleep 1; i=$((i+1)); done; '
              '/bin/ln -sf /dev/uart.bluetooth /dev/cu.BLTH; '
              'if [ -c /dev/uart.bluetooth ]; then /usr/sbin/chown root:wheel /dev/uart.bluetooth; '
              '/bin/chmod 0600 /dev/uart.bluetooth; fi; exec "$0" "$@"')

WIFI_LOADER = "usr/libexec/wifiFirmwareLoaderLegacy"
WIFI_LOADER_PLIST = "System/Library/LaunchDaemons/com.apple.wifiFirmwareLoaderLegacy.plist"

WS_SANDBOX = "System/Library/Sandbox/Profiles/com.apple.WindowServer.sb"
WS_SANDBOX_RULE = ('\n;; refract: iOS 内核的触摸屏驱动\n'
                   '(allow iokit-open (iokit-registry-entry-class "AppleMultitouchSPIUserClient"))\n'
                   '(allow iokit-set-properties (iokit-registry-entry-class "AppleMultitouchN1SPI"))\n'
                   '(allow file-read* (literal "/Library/Preferences/com.refract.touch.plist"))\n')

CA_PREFS = "Library/Preferences/com.apple.coreanimation.plist"

# 1 GB 内存减负：默认停掉高内存/高 GPU 占用的非必需后台任务
DISABLED_JOBS = (
    "System/Library/LaunchAgents/com.apple.mediaanalysisd.plist",
    "System/Library/LaunchDaemons/com.apple.mediaanalysisd.plist",
    "System/Library/LaunchAgents/com.apple.photoanalysisd.plist",
    "System/Library/LaunchAgents/com.apple.SoftwareUpdateNotificationManager.plist",
    "System/Library/LaunchDaemons/com.apple.icloud.findmydeviced.plist",
    "System/Library/LaunchDaemons/com.apple.findmymacd.plist",
    "System/Library/LaunchAgents/com.apple.findmymacmessenger.plist",
    "System/Library/LaunchAgents/com.apple.Siri.agent.plist",
    "System/Library/LaunchAgents/com.apple.suggestd.plist",
    "System/Library/LaunchAgents/com.apple.tipsd.plist",
    "System/Library/LaunchAgents/com.apple.gamed.plist",
    "System/Library/LaunchAgents/com.apple.ScreenTimeAgent.plist",
    "System/Library/LaunchAgents/com.apple.UsageTrackingAgent.plist",
    "System/Library/LaunchAgents/com.apple.studentd.plist",
    "System/Library/LaunchAgents/com.apple.siriknowledged.plist",
    "System/Library/LaunchAgents/com.apple.knowledge-agent.plist",
)


def _movz_w1(imm):
    return struct.pack("<I", 0x52800001 | (imm << 5))


def _patch_words(binary, words):
    data = bytearray(binary.read_bytes())
    for at, (old, new) in words.items():
        cur = bytes(data[at:at + 4])
        if cur == new:
            continue
        if cur != old:
            raise ValueError(f"{binary.name} +{at:#x} 原指令不符：{cur.hex()}")
        data[at:at + 4] = new
    binary.write_bytes(data)


def _moved(entry):
    return {path: path for path in entry["runtime"].get("moved_to", ())}


def _touch_plugin(root, mac):
    plugin = root / MT_PLUGIN / "Contents"
    (plugin / "MacOS").mkdir(parents=True, exist_ok=True)
    info = plistlib.loads((mac / MT_MAC_PLUGIN / "Contents/Info.plist").read_bytes())
    info["CFBundleIdentifier"] = "com.refract.MultitouchHID.touch"
    info["CFPlugInFactories"] = {MT_PROXY_FACTORY: "IOHIDPlugInFactory"}
    info["CFPlugInTypes"] = {"0516B563-B15B-11DA-96EB-0014519758EF": [MT_PROXY_FACTORY]}
    (plugin / "Info.plist").write_bytes(plistlib.dumps(info))
    binary = plugin / "MacOS/MultitouchHID"
    binary.unlink(missing_ok=True)
    subprocess.run([*CLANG_A7, "-bundle", "-framework", "CoreFoundation", "-framework", "IOKit", SNAP_RADIUS,
                    str(TOUCH / "touch_plugin.c"), "-o", str(binary)], check=True)
    return [ios_binary.sign(root / MT_PLUGIN)]


def _trackpadd(daemon, *, bluetooth):
    daemon.parent.mkdir(parents=True, exist_ok=True)
    daemon.unlink(missing_ok=True)
    extra = ["-DREFRACT_TRACKPAD_BT", str(HERE / "trackpad_bt.c")] if bluetooth else []
    subprocess.run([*CLANG_A7, "-framework", "CoreFoundation", "-framework", "IOKit",
                    str(TOUCH / "trackpadd.c"), *extra, "-o", str(daemon)], check=True)
    return ios_binary.sign(daemon, plistlib.dumps(TRACKPAD_ENTITLEMENTS))


def _agx_shim(root):
    shim = root / AGX_SHIM.lstrip("/")
    shim.parent.mkdir(parents=True, exist_ok=True)
    shim.unlink(missing_ok=True)
    subprocess.run([*CLANG_A7, "-fexceptions", "-dynamiclib", "-Wl,-no_warn_inits",
                    "-install_name", AGX_SHIM, "-lobjc",
                    str(HERE / "agx/agx_shim.c"), "-o", str(shim)], check=True)
    return ios_binary.sign(shim)


def _compiler_shim(root):
    path = root / SHIM_PATH
    path.unlink(missing_ok=True)
    subprocess.run([*CLANG_A7, "-Os", "-Wall", "-fvisibility=hidden", "-dynamiclib",
                    "-compatibility_version", "1.0", "-current_version", "1.0",
                    "-Wl,-no_fixup_chains", "-Wl,-no_warn_inits", "-Wl,-w",
                    "-install_name", f"/{SHIM_PATH}",
                    f"-Wl,-reexport_library,{root / REAL_PATH}",
                    str(HERE / "agx/agx_compiler_shim.c"), "-o", str(path)], check=True)
    return ios_binary.sign(path)


def _compiler_service(ctx, root, mac):
    service = root / COMPILER_SERVICE
    for src in (mac / COMPILER_SERVICE).rglob("*"):
        if src.is_file():
            dst = service / src.relative_to(mac / COMPILER_SERVICE)
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.unlink(missing_ok=True)
            shutil.copyfile(src, dst)
    executable = root / COMPILER_SERVICE_EXE
    executable.unlink(missing_ok=True)
    shutil.copyfile(userland.out_dir(ctx) / COMPILER_SERVICE_EXE, executable)
    ios_binary.replace_cstring(executable, *MTLCOMPILER_31001)
    executable.chmod(0o755)
    return ios_binary.sign(service, ios_binary.entitlements(executable))


def _bluetooth(root, mac):
    plist = plistlib.loads((mac / BT_DAEMON).read_bytes())
    plist.setdefault("EnvironmentVariables", {})["BT_HCI_TRANSPORT"] = BT_TRANSPORT
    plist["ProgramArguments"] = ["/bin/sh", "-c", BT_WRAPPER, *plist["ProgramArguments"]]
    (root / BT_DAEMON).parent.mkdir(parents=True, exist_ok=True)
    (root / BT_DAEMON).write_bytes(plistlib.dumps(plist))
    (root / BT_SANDBOX).parent.mkdir(parents=True, exist_ok=True)
    (root / BT_SANDBOX).write_text((mac / BT_SANDBOX).read_text() + BT_SANDBOX_RULE)


# 源码、驱动改法变了就整层重做
SOURCES = (*sorted(HERE.glob("agx/*.c")), *sorted(TOUCH.glob("*.c")), HERE / "trackpad_bt.c",
           Path(kernelmanagerd.__file__), Path(ios_binary.__file__),
           Path(driver.__file__), Path(agx14.__file__), agx14.ARGS_SOURCE, Path(agx15.__file__))


def _board_files(ctx, ios12, root):
    """J85、J86 的触摸匹配名相同，mtmergeprops 仍按本机机型找文件。"""
    (root / BT_STACK).parent.mkdir(parents=True, exist_ok=True)
    (root / BT_STACK).write_bytes(plistlib.dumps({hw(ctx)["product"]: {"BaudRate": BT_BAUD}}))
    props = Path(MT_FIRMWARE) / f"{device_model(ctx)}.mtprops"
    (root / props).parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ios12 / props, root / props)


def _trackpad_bt(ctx):
    return "kc.trackpad_bt" in ctx.t["patches"]


@layer.overlay(lambda ctx: f"macos-{ctx.native}-ipados", *SOURCES)
def build(ctx, root):
    from patches.lib.userland.dsc_derive.toolchain import setup
    setup()
    from patches.lib.userland.dsc_derive import derive
    from patches.lib.userland.dsc_derive.cache import CacheIndex

    ios12 = Path(ctx.mount_rootfs(ctx.native))
    ios15 = Path(ctx.mount_rootfs("j96"))
    mac = Path(ctx.mount_userland())
    work = root.parent

    # 1. 复制 A7 GPU bundle 资源与编译器 bundle 资源
    ignore = shutil.ignore_patterns("_CodeSignature", "PlugIns")
    shutil.copytree(ios12 / DRIVER, root / DRIVER, symlinks=True, ignore=ignore)
    shutil.copytree(ios12 / CORE, root / CORE12, symlinks=True, ignore=ignore)
    core_info_p = root / CORE12 / "Info.plist"
    core_info = plistlib.loads(core_info_p.read_bytes())
    core_info["CFBundleExecutable"] = "AGXCompilerCo12"
    core_info_p.write_bytes(plistlib.dumps(core_info))

    # 2. 蓝牙 / 触摸 / Wi-Fi 加载程序 / driverkitd / 沙盒 / CA 偏好 / 1 GB 内存减负
    (root / "usr/sbin").mkdir(parents=True, exist_ok=True)
    shutil.copy2(ios12 / "usr/sbin/BlueTool", root / "usr/sbin/BlueTool")
    ios_binary.replace_cstring(root / "usr/sbin/BlueTool", *BT_SLEEP)
    _bluetooth(root, mac)
    _board_files(ctx, ios12, root)
    (root / "usr/libexec").mkdir(parents=True, exist_ok=True)
    shutil.copy2(ios15 / "usr/libexec/mtmergeprops", root / "usr/libexec/mtmergeprops")
    shutil.copyfile(ios15 / MT_MERGE_DAEMON, root / MT_MERGE_DAEMON)
    shutil.copy2(ios15 / "usr/libexec/driverkitd", root / "usr/libexec/driverkitd")
    shutil.copyfile(ios15 / DRIVERKIT_DAEMON, root / DRIVERKIT_DAEMON)
    if (ios12 / WIFI_LOADER).is_file():
        shutil.copy2(ios12 / WIFI_LOADER, root / WIFI_LOADER)
    if (ios12 / WIFI_LOADER_PLIST).is_file():
        shutil.copyfile(ios12 / WIFI_LOADER_PLIST, root / WIFI_LOADER_PLIST)

    (root / WS_SANDBOX).parent.mkdir(parents=True, exist_ok=True)
    (root / WS_SANDBOX).write_text((mac / WS_SANDBOX).read_text() + WS_SANDBOX_RULE)
    (root / CA_PREFS).parent.mkdir(parents=True, exist_ok=True)
    (root / CA_PREFS).write_bytes(plistlib.dumps({"CAEnableDisplayICC": False}))

    for rel in DISABLED_JOBS:
        src = mac / rel
        if src.is_file():
            pl = plistlib.loads(src.read_bytes())
            pl["Disabled"] = True
            dst = root / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(plistlib.dumps(pl))

    # kernelmanagerd 查询专用补丁（释放 HostSpecialPort 15 给 driverkitd）
    hashes = []
    kmd_data = bytearray((userland.out_dir(ctx) / kernelmanagerd.BINARY).read_bytes())
    kernelmanagerd.apply(kernelmanagerd.BINARY, kmd_data)
    hashes += [h.hex() for h, _ in arm64e.rehash_macho(kmd_data)]
    (root / kernelmanagerd.BINARY).write_bytes(kmd_data)
    (root / kernelmanagerd.BINARY).chmod(0o755)
    (root / kernelmanagerd.DAEMON).write_bytes(kernelmanagerd.daemon((mac / kernelmanagerd.DAEMON).read_bytes()))

    for plist in root.rglob("Info.plist"):
        ios_binary.retarget_plist(plist)

    # 3. 派生 iPadOS 15.8.8 MTLCompiler 工具链 + 独立可执行文件重目标/重签
    log.log(f"搬 {device_model(ctx)}/iPadOS 用户态部件：AGXMetalA7、AGXCompilerCo12、MTLCompiler、BlueTool、触摸插件…")
    with CacheIndex(ios15 / IOS_CACHE) as src15, CacheIndex(mac / MAC_CACHE) as target:
        own15, real = set(IOS15_TOOLCHAIN), set(target.images)
        map15 = {dep: PLACE15.get(dep) or ios_binary.mac_path(dep, real, own15)
                 for lib in IOS15_TOOLCHAIN for dep in (l["path"] for l in src15.images[lib].loads)}
        for dep, path in map15.items():
            if dep not in real and dep not in own15:
                target.images[dep] = target.images[path]

        for rel, src_root in (("usr/sbin/BlueTool", ios12), ("usr/libexec/mtmergeprops", ios15),
                              ("usr/libexec/driverkitd", ios15), (WIFI_LOADER, ios12)):
            binary = root / rel
            if not binary.is_file():
                continue
            ent = ios_binary.entitlements(src_root / rel)
            ios_binary.retarget(binary, {p: PLACE15.get(p) or ios_binary.mac_path(p, real, own15) for p in ios_binary.loads(binary)})
            hashes.append(ios_binary.sign(binary, ent))

        hashes.append(_compiler_service(ctx, root, mac))
        hashes.append(_agx_shim(root))
        hashes += _touch_plugin(root, mac)
        bluetooth = _trackpad_bt(ctx)
        hashes.append(_trackpadd(root / TRACKPAD_DAEMON, bluetooth=bluetooth))
        (root / HIDLIB_LINK[0]).parent.mkdir(parents=True, exist_ok=True)
        (root / HIDLIB_LINK[0]).symlink_to(HIDLIB_LINK[1])
        (root / TRACKPAD_PLIST).parent.mkdir(parents=True, exist_ok=True)
        (root / TRACKPAD_PLIST).write_bytes(plistlib.dumps(TRACKPAD_ON_DEMAND if bluetooth else TRACKPAD_PLIST_DATA))

        for lib in IOS15_TOOLCHAIN:
            extracted = derive.extract(src15, lib, work / "extracted15")
            entry = derive.build_one(lib, extracted, work / "libs15", work, src15, target,
                                     derive.Resolver(src15), nearest_export=True)
            binary = root / PLACE15[lib].lstrip("/")
            binary.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(work / "libs15" / lib.lstrip("/"), binary)
            if lib.endswith("/MTLCompiler"):
                ios_binary.replace_cstring(binary, *MTLCOMPILER_LIBDIR)
                _patch_words(binary, MTLCOMPILER_WORDS)
            ios_binary.retarget(binary, {**_moved(entry), **map15, lib: PLACE15[lib]})
            binary.chmod(0o755)
            hashes.append(ios_binary.sign(binary))

    # 4. 拷贝 iPadOS 15 Metal 头文件与运行库
    clang_dst = root / TOOLCHAIN_DIR.lstrip("/") / "lib/clang"
    shutil.copytree(ios15 / METAL_CLANG, clang_dst, symlinks=True)

    # 5. 从 12.5.8 DSC 派生 AGXMetalA7、AGXCompilerReal、libLL12 并适配 macOS 12.6
    libs12 = (
        (f"/{DRIVER}/AGXMetalA7", f"{DRIVER}/AGXMetalA7", False),
        (f"/{CORE}/AGXCompilerCore", REAL_PATH, True),
        (f"/{LLVM}", LLVM12, True),
    )
    own12 = {lib for lib, _, _ in libs12}
    place12 = {f"/{CORE}/AGXCompilerCore": f"/{REAL_PATH}", f"/{LLVM}": f"/{LLVM12}"}
    with CacheIndex(ios12 / IOS_CACHE) as src12, CacheIndex(mac / MAC_CACHE) as target:
        real = set(target.images)
        map12 = {}
        for lib, _, _ in libs12:
            for l in src12.images[lib].loads:
                dep = l["path"]
                map12[dep] = place12.get(dep) or ios_binary.mac_path(dep, real, own12)
        for dep, path in map12.items():
            if dep not in real and dep not in own12:
                target.images[dep] = target.images[path]

        for lib, dest, private in libs12:
            stage = work / "stage12" / Path(lib).name
            extracted = derive.extract(src12, lib, stage / "extracted")
            entry = derive.build_one(lib, extracted, stage / "out", stage, src12, target,
                                     derive.Resolver(src12), nearest_export=True)
            data = bytearray((stage / "out" / lib.lstrip("/")).read_bytes())
            if private:
                driver._drop_weak(data)
            if lib == f"/{DRIVER}/AGXMetalA7":
                driver._adapt_driver(data, agx15.DRIVER_EDITS)
                agx14.adapt(data)
                for at, (old_w, sel) in AGX_A7_SELECTORS.items():
                    cur = struct.unpack_from("<I", data, at)[0]
                    if cur != old_w:
                        raise ValueError(f"AGXMetalA7 +{at:#x} 原指令不符：{cur:#x}")
                    data[at:at + 4] = _movz_w1(sel + SELECTOR_BIAS)
            for old, new in RENAMES12:
                data = data.replace(old, new)
            if dest == REAL_PATH:
                data = data.replace(f"/{SHIM_PATH}".encode(), f"/{REAL_PATH}".encode())
            binary = root / dest
            binary.parent.mkdir(parents=True, exist_ok=True)
            binary.write_bytes(data)
            extra = (AGX_SHIM,) if lib == f"/{DRIVER}/AGXMetalA7" else ()
            retarget_map = {**_moved(entry), **map12,
                            f"/{SHIM_PATH}": f"/{SHIM_PATH}",
                            f"/{REAL_PATH}": f"/{REAL_PATH}",
                            f"/{LLVM12}": f"/{LLVM12}",
                            lib: f"/{dest}"}
            if dest == REAL_PATH:
                retarget_map[f"/{SHIM_PATH}"] = f"/{REAL_PATH}"
            ios_binary.retarget(binary, retarget_map, extra)
            binary.chmod(0o755)
            hashes.append(ios_binary.sign(binary))

    hashes.append(_compiler_shim(root))
    hashes.append(ios_binary.sign(root / DRIVER))
    hashes.append(ios_binary.sign(root / CORE12))

    shutil.rmtree(work / "extracted15", ignore_errors=True)
    shutil.rmtree(work / "libs15", ignore_errors=True)
    shutil.rmtree(work / "stage12", ignore_errors=True)
    return hashes


class Ipados(layer.Layer):
    id = "rootfs.ipados"
    note = "原机 12.5.8 A7 Metal 驱动/编译器 + iPadOS 15 MTLCompiler/driverkitd/触摸/蓝牙/Wi-Fi 加载程序"
    build = staticmethod(build)
