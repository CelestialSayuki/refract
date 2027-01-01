"""17 把 USB 接基带的那条路删了（J72 的 Mav7 走 HSIC）：libUSBTransport、libBasebandCapabilities 没了，用它们的库也
都不再链接。把 16.7.16 的基带和电话库整套搬过来。17 缓存里还有别的库依赖同名的那些，抽不掉，搬来的改名并存。
CoreTelephony 和 CellularPlanManager 也要带：16 的 CommCenter 用的 CSIPhoneNumber 匹配名单、蜂窝套餐请求类 17 删了；
AppleConvergedFirmwareUpdater 也要带：16 的 BBUpdater 用的 ACFUFDR::getDataLocalCopy 17 没有。
16 的机型补丁见同目录 baseband_product.py。没上机。
"""
from pathlib import Path
import struct

from core.patch import Patch
from patches.device.s5l8960x.ios17.rootfs import baseband_product
from patches.lib.userland import macho_patch
from patches.lib.userland.dyld_cache import CACHE
from patches.lib.userland.dsc_derive.toolchain import setup
from patches.system.ios16.rootfs import derive
from patches.system.ios16.rootfs.common import record, recorded, source, system

LIB, PRIVATE, FRAMEWORKS = "/usr/lib/", "/System/Library/PrivateFrameworks/", "/System/Library/Frameworks/"
SUPPORT = FRAMEWORKS + "CoreTelephony.framework/Support/"
STACK = (
    FRAMEWORKS + "CoreTelephony.framework/CoreTelephony",
    *(SUPPORT + f"lib{n}.dylib" for n in ("CommCenterAWDMetrics", "CommCenterBase", "CommCenterCNTargetData", "CommCenterCommandDrivers",
                                          "CommCenterKCommandDrivers", "CommCenterMCommandDrivers", "CellularDecoders", "SystemDetermination")),
    SUPPORT + "CTParser.framework/CTParser",
    PRIVATE + "IPTelephony.framework/Support/libIPTelephony.dylib",
    *(PRIVATE + f"{n}.framework/{n}" for n in ("ABMHelper", "AppleBasebandManager", "AppleBasebandServices",
                                                "TelephonyXPCClient", "TelephonyXPCServer", "CellularPlanManager",
                                                "AppleConvergedFirmwareUpdater")),
    *(LIB + f"lib{n}.dylib" for n in (
        "ATCommandStudioDynamic", "BBUpdaterDynamic", "BasebandCapabilities", "BasebandCommandDrivers", "BasebandCommandDriversARI",
        "BasebandCommandDriversQMI", "BasebandDiagnostic", "BasebandManager", "BasebandManagerICE", "ETLDIAGLoggingDynamic", "ETLDLFDynamic",
        "ETLDLOADCoreDumpDynamic", "ETLDLOADDynamic", "ETLDMCDynamic", "ETLDynamic", "ETLEFSDumpDynamic", "ETLSAHDynamic", "H5Dynamic",
        "KTLDynamic", "PCITransport", "QMIParserDynamic", "RemoteTelephonyTransport", "TelephonyBasebandDynamic", "TelephonyDebugDynamic",
        "TelephonyIOKitDynamic", "TelephonyUSBDynamic", "TelephonyUtilDynamic", "USBTransport", "mav_ipc_router_dynamic")),
)
NUMBERS = (0x200000000, 0x200000002, 0x200000010, 0x200000018, 0x200000020)    # 成对的 32 位常量，碰巧落在缓存地址范围里


def renames(taken):
    """taken：目标缓存里已有的库。它们的名字末两个字符换成 16，长度不变，直接改加载命令里的字符串。"""
    result = {}
    for path in STACK:
        if path in taken:
            suffix = ".dylib" if path.endswith(".dylib") else ""
            result[path] = path.removesuffix(suffix)[:-2] + "16" + suffix
    if len(set(result.values())) != len(result) or any(len(a) != len(b) for a, b in result.items()):
        raise ValueError("基带库改名后重名或长度变了")
    return result


def rename(data, mapping):
    """改自己的 install name、对别的搬来库的依赖，以及代码里 dlopen 用的路径；长度不变，直接换字符串。"""
    for old, new in mapping.items():
        data = data.replace(old.encode() + b"\0", new.encode() + b"\0")
    return data


BINARIES = tuple(SUPPORT[1:] + n for n in ("CommCenter", "CommCenterRootHelper", "CommCenterMobileHelper"))
DONOR = "j71s"                                  # 16.7.16 的 iPad 5，与装 16 用的是同一份


def aliases(cache):
    """AppleBasebandManager 把 TelephonyXPC 的常量换名（abm::）再导出，引用方的 __got 记的是新名。"""
    from patches.lib.userland.dsc_derive.cache import CacheIndex
    with CacheIndex(cache) as index:
        records = index.images[PRIVATE + "AppleBasebandManager.framework/AppleBasebandManager"].records
        return {r.import_name.decode(): r.name.decode() for r in records if r.flags & 8 and r.import_name}


WATCHDOGD = "usr/libexec/watchdogd"


def unmonitor(data):
    """17 的 watchdogd 盯着 CommCenter 的 com.apple.commcenter.oswatchdog，16 的 CommCenter 不应答，会被当成卡死。
    把监视表里这一项置成停用（watchdogd 自己停用某项时写的就是项首这个字节）。项里依次是：标志、标签、端口名。"""
    def pointers(text):
        target = data.find(b"\0" + text + b"\0") + 1
        return [at for at in range(0, len(data) - 7, 8) if struct.unpack_from("<Q", data, at)[0] & 0xfffffffff == target]

    found = pointers(b"com.apple.commcenter.oswatchdog")
    if len(found) != 1 or found[0] - 8 not in pointers(b"com.apple.CommCenter") or data[found[0] - 16]:
        raise ValueError("watchdogd 的监视表与预期不符")
    return data[:found[0] - 16] + b"\1" + data[found[0] - 15:]


def unalias(path, same):
    """按 aliases 改名只换名字不换库：绑在 TelephonyXPCClient 上的 abm:: 名那边没有（CommCenter 一启动就被 dyld 杀），换回原名。"""
    from runtime_libraries import bindings, commands, segments
    from patches.system.ios16.rootfs import agx
    original = {new: old for old, new in same.items()}
    data = Path(path).read_bytes()
    cmds, layout = list(commands(data)), segments(data)
    libs = [data[p + struct.unpack_from("<I", data, p + 8)[0]:p + size].split(b"\0")[0].decode()
            for kind, p, size in cmds if kind in (0xc, 0x80000018, 0x8000001f, 0x20, 0x80000023)]
    dyld = next(p for kind, p, _ in cmds if kind == 0x80000022)
    names, slots = {}, {}
    for r in bindings(data, *struct.unpack_from("<II", data, dyld + 16)):
        symbol = r["symbol"].decode()
        if symbol in original and r["ordinal"] > 0 and "/TelephonyXPCClient.framework/" in libs[r["ordinal"] - 1]:
            at = layout[r["segment"]]["vm"] + r["offset"]
            names[at], slots[at] = original[symbol], at
    if slots:
        agx._rename_binds(Path(path), {"names": names}, slots)
    return len(slots)


class BasebandStack(Patch):
    id = "rootfs.baseband_stack"
    layer = "rootfs"
    role = "overlay"
    feature = "baseband"
    note = "16.7.16 的基带和电话库、CommCenter，认本机的 Mav7"
    versions = ("ios17",)
    requires = ("rootfs.base_stream",)
    checkpoint_version = "unalias-v1"

    def signing_inputs(self, ctx):
        return recorded(ctx, "baseband_stack")

    def launchd_edit(self, ctx, cache):
        """16 的 CommCenter 还要注册 com.apple.ipTelephony，17 的任务里没有。"""
        for name in ("CommCenter", "CommCenter-noncellular"):
            cache["LaunchDaemons"][f"/System/Library/LaunchDaemons/com.apple.{name}.plist"]["MachServices"]["com.apple.ipTelephony"] = True

    def apply(self, ctx, art=None):
        src, old, hashes = source(ctx), source(ctx, DONOR), {}
        work = src.out / "baseband"
        cache = old.image("cryptex_os") / CACHE
        setup()
        same = aliases(cache)
        # 16 缓存把各库的 GOT 合并到了库外，要走 same_version 那条带 GOT 还原的派生
        done = derive.same_version(cache, src, {path: {"same": same, "numbers": NUMBERS, "nearest_export": True} for path in STACK}, work)
        from patches.lib.userland.dsc_derive.cache import CacheIndex
        with CacheIndex(src.shared_cache) as target:
            mapping = renames(target.images)
        for path in done.values():
            unalias(path, same)
        baseband_product.apply(cache, done)
        files = [(mapping.get(library, library)[1:], path) for library, path in done.items()]
        files += [(name, old.image("os") / name) for name in BINARIES]
        watchdogd = work / "watchdogd"
        watchdogd.write_bytes(unmonitor((Path(ctx.mount_userland()) / WATCHDOGD).read_bytes()))
        files.append((WATCHDOGD, watchdogd))
        signed = work / "signed"
        for dest, origin in files:
            path = signed / dest
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(rename(Path(origin).read_bytes(), mapping))
            macho_patch.sign(path, *macho_patch.PAGE_4K, *macho_patch.SHA256, macho_patch.PRESERVE)
            path.chmod(0o755)
            hashes[dest] = macho_patch.cdhash(path)
        system(ctx)                             # 挂上 System
        ctx.ssh.deploy_layer(signed)            # 一次传完；逐个 put 每个文件要连六次 SSH，51 个要两分多钟
        record(src, "baseband_stack", hashes.values())
        ctx.patch_reports[self.id] = hashes
