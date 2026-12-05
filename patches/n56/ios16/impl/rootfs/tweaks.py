"""iOS 16 rootless tweak 注入（refract 原生最小版，搬 palera1n systemhook 的核心逻辑）。

内核侧已就绪：KPF 的 dyld 模块在 16.7.16 上匹配成功。用户态三件事：
  1. n56-systemhook.dylib（tools/n56-systemhook）编译 + 4K 签名，放 System16 的 /usr/lib/
     （launchd 加载时即可用，不依赖 Data 已挂）。它用 DYLD_INTERPOSE 钩 posix_spawn，
     给子进程追加 DYLD_INSERT_LIBRARIES=自己，注入沿进程树传播（amfi_get_out_of_my_way=1
     让平台二进制也认）。
  2. 给 System16 的 /sbin/launchd 插一条 LC_LOAD_WEAK_DYLIB 指向 systemhook，重签（保留
     launchd 的 entitlements/flags）。弱加载：systemhook 缺失/坏了 launchd 照常起。
  3. 从已固定的 palera1n binpack 取 ellekit 运行时（libellekit.dylib + CydiaSubstrate），
     放 Data16 的 /var/jb/usr/lib、/var/jb/Library/Frameworks，建 /var/jb/usr/lib/TweakInject。
     tweak（Sileo 装到 TweakInject）由 systemhook 按进程 Filter 懒加载。

安全模式：refract.py boot --safe-mode（boot-args refract_safe=1）时 systemhook 完全惰性，
用于卸载有问题的 tweak。
"""
import struct
import subprocess
from pathlib import Path

from patches.n56.ios16.impl.rootfs.common import OUT, REPO, os_root, put, sign

SRC = REPO / "tools/n56-systemhook/systemhook.c"
SYSTEMHOOK_SYS = "usr/lib/n56-systemhook.dylib"           # System 卷路径（= 注入路径）
JB = "jb"                                                 # Data16 上 /var/jb
LAUNCHD = "sbin/launchd"
LC_LOAD_WEAK_DYLIB = 0x80000018
WORK = OUT / "tweaks"

# ellekit 运行时（binpack 内路径 → Data16 /var/jb 内路径 / 安装 id）
ELLEKIT = [
    ("usr/lib/libellekit.dylib", "usr/lib/libellekit.dylib", "/var/jb/usr/lib/libellekit.dylib"),
    ("Library/Frameworks/CydiaSubstrate.framework/CydiaSubstrate",
     "Library/Frameworks/CydiaSubstrate.framework/CydiaSubstrate",
     "/var/jb/Library/Frameworks/CydiaSubstrate.framework/CydiaSubstrate"),
]


def _build_systemhook():
    WORK.mkdir(parents=True, exist_ok=True)
    out = WORK / "n56-systemhook.dylib"
    sdk = subprocess.run(["xcrun", "--sdk", "iphoneos", "--show-sdk-path"],
                         capture_output=True, text=True)
    if sdk.returncode:
        raise RuntimeError("n56-systemhook 需要 iPhoneOS SDK（依赖 CoreFoundation）；"
                           "此补丁目前只在 macOS 构建主机上构建")
    subprocess.run(["clang", "-arch", "arm64", "-isysroot", sdk.stdout.strip(),
                    "-miphoneos-version-min=14.0", "-dynamiclib", "-O2", "-Wall",
                    "-framework", "CoreFoundation", "-install_name", "/" + SYSTEMHOOK_SYS,
                    "-Wl,-not_for_dyld_shared_cache", str(SRC), "-o", str(out)],
                   check=True, capture_output=True)
    cdhash = sign(out)
    return out, cdhash


def _stage_ellekit():
    from patches.lib.palera1n_upstream import artifacts
    staged = []
    with artifacts.binpack_volume(WORK) as volume:
        for src_rel, dst_rel, new_id in ELLEKIT:
            local = WORK / "ellekit" / dst_rel
            local.parent.mkdir(parents=True, exist_ok=True)
            local.write_bytes((volume / src_rel).read_bytes())
            if new_id is not None:
                # 重定 install id 到 /var/jb，并 4K 重签（amfi_get_out_of_my_way 覆盖信任）
                subprocess.run(["install_name_tool", "-id", new_id, str(local)],
                               check=True, capture_output=True)
                sign(local)
            staged.append((local, dst_rel))
    return staged


def _patch_launchd():
    """构建期对系统镜像里的 /sbin/launchd 插 LC_LOAD_WEAK_DYLIB，重签（保留原 entitlements）。"""
    data = bytearray((os_root() / LAUNCHD).read_bytes())
    if struct.unpack_from("<I", data, 0)[0] != 0xFEEDFACF:
        raise ValueError("launchd 不是 arm64 Mach-O")
    ncmds, sizeofcmds = struct.unpack_from("<II", data, 16)
    name = b"/" + SYSTEMHOOK_SYS.encode() + b"\0"
    cmdsize = (24 + len(name) + 7) // 8 * 8
    # 已插过则跳过（幂等）
    off, first = 32, 1 << 60
    for _ in range(ncmds):
        cmd, cs = struct.unpack_from("<II", data, off)
        if cmd == LC_LOAD_WEAK_DYLIB and name.rstrip(b"\0") in data[off:off + cs]:
            raise ValueError("launchd 已插入 systemhook（重复构建？）")
        if cmd == 0x19:
            nsects, = struct.unpack_from("<I", data, off + 64)
            so = off + 72
            for _ in range(nsects):
                o, = struct.unpack_from("<I", data, so + 48)
                if o:
                    first = min(first, o)
                so += 80
        off += cs
    at = 32 + sizeofcmds
    if at + cmdsize > first:
        raise ValueError("launchd load command 区空间不足")
    if any(data[at:at + cmdsize]):
        raise ValueError("launchd 插入位置不是零 padding")
    payload = struct.pack("<IIIIII", LC_LOAD_WEAK_DYLIB, cmdsize, 24, 0, 0, 0) + name
    data[at:at + cmdsize] = payload + b"\0" * (cmdsize - len(payload))
    struct.pack_into("<II", data, 16, ncmds + 1, sizeofcmds + cmdsize)
    out = WORK / "launchd"
    out.write_bytes(data)
    cdhash = sign(out)   # common.sign 默认保留 identifier/entitlements/requirements/flags
    return out, cdhash


def build():
    WORK.mkdir(parents=True, exist_ok=True)
    hook, hook_cdhash = _build_systemhook()
    launchd, launchd_cdhash = _patch_launchd()
    ellekit = _stage_ellekit()
    (OUT / "tweaks.cdhashes").write_text(f"{hook_cdhash}\n{launchd_cdhash}\n")
    return dict(systemhook_cdhash=hook_cdhash, launchd_cdhash=launchd_cdhash,
                ellekit=[r for _, r in ellekit], systemhook=str(hook), launchd=str(launchd))


def deploy(ctx, rd, system, data):
    """system/data：System16、Data16 挂载点。"""
    report = build()
    # System16：systemhook（launchd 加载时可用）+ 打了弱加载补丁的 launchd
    put(rd, WORK / "n56-systemhook.dylib", f"{system}/{SYSTEMHOOK_SYS}", 0o755)
    put(rd, WORK / "launchd", f"{system}/{LAUNCHD}", 0o755)
    # Data16 /var/jb：ellekit 运行时 + TweakInject 目录（Sileo 把 tweak 装这里）
    for src_rel, dst_rel, _ in ELLEKIT:
        put(rd, WORK / "ellekit" / dst_rel, f"{data}/{JB}/{dst_rel}", 0o755)
    rd.sh(f'mkdir -p "{data}/{JB}/usr/lib/TweakInject" && /usr/sbin/chown 0:0 "{data}/{JB}/usr/lib/TweakInject"')
    return report
