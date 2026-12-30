"""各版本共用的 tweak 注入底料（搬 palera1n systemhook 的核心逻辑）。

- build_systemhook(work, jb_prefix, sign)：编译 systemhook.c（DYLD_INTERPOSE 钩
  posix_spawn 传播 DYLD_INSERT，按进程 Filter 懒加载 <jb_prefix>/usr/lib/TweakInject 下的
  tweak，refract_safe=1 时惰性），4K 签名。jb_prefix：rootless="/var/jb"，rootful=""。
- stage_ellekit(work, jb_prefix, sign)：从已固定校验的 palera1n binpack 取 libellekit.dylib
  与 CydiaSubstrate，重定 install id 到 <jb_prefix> 下，4K 重签。
- patch_launchd(stock)：给 /sbin/launchd 插 LC_LOAD_WEAK_DYLIB → SYSTEMHOOK_SYS（System 卷，
  launchd 加载时即可用），返回打补丁后的字节；弱加载保证 systemhook 缺失/坏了 launchd 照常起。
  已插过会报错；部署前用 has_systemhook(data) 判断，重跑 finalize 时跳过。

systemhook 放 System 卷 SYSTEMHOOK_SYS；ellekit/TweakInject 放 <jb_prefix>（rootless 在
Data 的 /var/jb，rootful 在 System 根）。
"""
import gzip
import io
import struct
import subprocess
import tarfile
from pathlib import Path

from core.iosbuild import build_macho, install_name_tool

SRC = Path(__file__).with_name("systemhook.c")
SYSTEMHOOK_SYS = "usr/lib/refract-systemhook.dylib"       # System 卷路径（= 注入路径）
LC_LOAD_WEAK_DYLIB = 0x80000018

# ellekit 运行时：binpack 内路径 → 目标相对 <jb_prefix> 的路径 → install id 相对路径（None=不改 id）
ELLEKIT = [
    ("usr/lib/libellekit.dylib", "usr/lib/libellekit.dylib", "usr/lib/libellekit.dylib"),
    ("Library/Frameworks/CydiaSubstrate.framework/CydiaSubstrate",
     "Library/Frameworks/CydiaSubstrate.framework/CydiaSubstrate",
     "Library/Frameworks/CydiaSubstrate.framework/CydiaSubstrate"),
]

ELLEKIT_VERSION = "1.1.3"
PACKAGE = "ellekit"                         # 和官方同名：官方新版在 Sileo 里就是普通升级


def build_systemhook(work, jb_prefix, sign):
    """编译 + 4K 签名 systemhook。jb_prefix 决定 tweak 目录前缀（rootless /var/jb，rootful 空）。"""
    work = Path(work)
    work.mkdir(parents=True, exist_ok=True)
    out = work / "refract-systemhook.dylib"
    build_macho(SRC, out, "14.0", frameworks=("CoreFoundation",), dylib="/" + SYSTEMHOOK_SYS,
                cflags=("-Wall", f'-DJB_PREFIX="{jb_prefix}"', "-Wl,-not_for_dyld_shared_cache"))
    return out, sign(out)


def stage_ellekit(work, jb_prefix, sign):
    """从 binpack 取 ellekit 运行时，重定 id 到 <jb_prefix>，4K 重签。返回 [(本地路径, 相对路径)]。"""
    from patches.jailbreak.palera1n.upstream import artifacts
    work = Path(work)
    staged = []
    with artifacts.binpack_volume(work) as volume:
        for src_rel, dst_rel, id_rel in ELLEKIT:
            local = work / "ellekit" / dst_rel
            local.parent.mkdir(parents=True, exist_ok=True)
            local.write_bytes((volume / src_rel).read_bytes())
            if id_rel is not None:
                subprocess.run([*install_name_tool(), "-id", f"{jb_prefix}/{id_rel}", str(local)],
                               check=True, capture_output=True)
                sign(local)
            staged.append((local, dst_rel))
    return staged



def build_deb(work, jb_prefix, staged):
    """把已放好的 ellekit 登记成软件包：提供 mobilesubstrate 这个依赖名，并把插件的老安装目录指到 TweakInject。
    不带官方包的 loader：注入由 systemhook 负责；换成官方包时 systemhook 会跳过它的 loader。"""
    from patches.jailbreak.palera1n.upstream.sileo import _ar
    root = f"{jb_prefix}/".lstrip("/")
    library = f"{jb_prefix}/usr/lib/libellekit.dylib"
    links = {"Library/MobileSubstrate/DynamicLibraries": f"{jb_prefix}/usr/lib/TweakInject",
             **{f"usr/lib/{name}.dylib": library for name in ("libsubstrate", "libhooker", "libblackjack")}}
    control = f"""Package: {PACKAGE}
Name: ElleKit (Refract)
Version: {ELLEKIT_VERSION}
Architecture: {"iphoneos-arm64" if jb_prefix else "iphoneos-arm"}
Maintainer: Refract
Section: Tweak Injection
Provides: mobilesubstrate (= 99), org.coolstar.libhooker (= 1.6.9)
Conflicts: mobilesubstrate, org.coolstar.libhooker, com.ex.substitute, science.xnu.substitute
Replaces: mobilesubstrate, org.coolstar.libhooker, com.ex.libsubstitute
Description: Refract 自带的 ElleKit
"""

    def pack(files, links=(), folders=()):
        out = io.BytesIO()
        with tarfile.open(fileobj=out, mode="w", format=tarfile.GNU_FORMAT) as tar:
            names = {*files, *links, *folders}
            parents = {str(p) for n in names for p in Path(n).parents if str(p) != "."} | set(folders)
            for name in sorted(parents | names):
                info = tarfile.TarInfo("./" + name)
                info.mode = 0o755
                if name in files:
                    info.mode, info.size = files[name][1], len(files[name][0])
                elif name in links:
                    info.type, info.linkname = tarfile.SYMTYPE, links[name]
                else:
                    info.type = tarfile.DIRTYPE
                tar.addfile(info, io.BytesIO(files[name][0]) if name in files else None)
        return gzip.compress(out.getvalue(), mtime=0)

    deb = Path(work) / "refract-ellekit.deb"
    deb.write_bytes(_ar([
        ("debian-binary", b"2.0\n"),
        ("control.tar.gz", pack({"control": (control.encode(), 0o644)})),
        ("data.tar.gz", pack({root + dest: (Path(local).read_bytes(), 0o755) for local, dest in staged},
                             {root + name: to for name, to in links.items()}, (root + "usr/lib/TweakInject",)))]))
    return deb


def has_systemhook(data):
    """launchd 里是否已有指向 systemhook 的 LC_LOAD_WEAK_DYLIB（上次 finalize 已打过）。"""
    if len(data) < 32 or struct.unpack_from("<I", data, 0)[0] != 0xFEEDFACF:
        raise ValueError("launchd 不是 arm64 Mach-O")
    ncmds, = struct.unpack_from("<I", data, 16)
    name = b"/" + SYSTEMHOOK_SYS.encode()
    off = 32
    for _ in range(ncmds):
        cmd, cs = struct.unpack_from("<II", data, off)
        if cmd == LC_LOAD_WEAK_DYLIB and name in data[off:off + cs]:
            return True
        off += cs
    return False


def patch_launchd(stock):
    """给 launchd 插 LC_LOAD_WEAK_DYLIB → systemhook；返回打补丁后的字节（未签名）。"""
    data = bytearray(stock)
    if struct.unpack_from("<I", data, 0)[0] != 0xFEEDFACF:
        raise ValueError("launchd 不是 arm64 Mach-O")
    ncmds, sizeofcmds = struct.unpack_from("<II", data, 16)
    name = b"/" + SYSTEMHOOK_SYS.encode() + b"\0"
    cmdsize = (24 + len(name) + 7) // 8 * 8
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
    return bytes(data)
