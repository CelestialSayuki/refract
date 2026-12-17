"""iOS 二进制搬到 macOS 用户态：LC_BUILD_VERSION 改平台、依赖改成 macOS 路径、Info.plist 平台键、4K 页 ad-hoc 重签。"""
import plistlib
import re
import struct
import subprocess

LC_BUILD_VERSION, PLATFORM_IOS, PLATFORM_MACOS = 0x32, 2, 1
LC_LOAD_WEAK_DYLIB, LC_SEGMENT_64 = 0x80000018, 0x19
MACOS_MIN, MACOS_SDK = 0x000c0000, 0x000c0600          # 12.0 / 12.6


def loads(binary):
    data = binary.read_bytes()
    ncmds, = struct.unpack_from("<I", data, 16)
    off, out = 32, []
    for _ in range(ncmds):
        cmd, size = struct.unpack_from("<II", data, off)
        if cmd in (0xc, 0x80000018, 0x8000001f, 0x80000023):
            at = struct.unpack_from("<I", data, off + 8)[0]
            out.append(data[off + at:off + size].split(b"\0", 1)[0].decode())
        off += size
    return out


def retarget(binary, mapping, extra=()):
    """LC_BUILD_VERSION iOS → macOS 12；依赖改成 macOS 路径，extra 追加为新依赖。"""
    subprocess.run(["codesign", "--remove-signature", str(binary)], check=True, capture_output=True)
    data = bytearray(binary.read_bytes())
    ncmds, = struct.unpack_from("<I", data, 16)
    off, hits = 32, 0
    for _ in range(ncmds):
        cmd, size = struct.unpack_from("<II", data, off)
        if cmd == LC_BUILD_VERSION:
            if struct.unpack_from("<I", data, off + 8)[0] != PLATFORM_IOS:
                raise ValueError(f"{binary.name} LC_BUILD_VERSION 不是 iOS")
            struct.pack_into("<III", data, off + 8, PLATFORM_MACOS, MACOS_MIN, MACOS_SDK)
            hits += 1
        off += size
    if hits != 1:
        raise ValueError(f"{binary.name} LC_BUILD_VERSION 数量不对")
    binary.write_bytes(relink(data, mapping, extra))


def relink(data, mapping, extra=()):
    """依赖路径换成 macOS 的：重排 load command（彼此不引用位置），用掉头后的零填充。
    extra 的 LC_LOAD_DYLIB 追加在最后，已有依赖的序号不变。
    install_name_tool 不收派生库（LINKEDIT 顺序不合它的要求）。"""
    ncmds, sizeofcmds = struct.unpack_from("<II", data, 16)
    first, off, out = None, 32, bytearray()
    for _ in range(ncmds):
        cmd, size = struct.unpack_from("<II", data, off)
        body = data[off:off + size]
        if cmd == 0x19:
            for i in range(struct.unpack_from("<I", data, off + 64)[0]):
                at = struct.unpack_from("<I", data, off + 72 + i * 80 + 48)[0]
                if at and (first is None or at < first):
                    first = at
        if cmd in (0xc, 0xd, 0x80000018, 0x8000001f, 0x80000023):            # 含 LC_ID_DYLIB
            name_at = struct.unpack_from("<I", body, 8)[0]
            old = bytes(body[name_at:]).split(b"\0", 1)[0].decode()
            if mapping[old] != old:
                name = mapping[old].encode() + b"\0"
                size = (name_at + len(name) + 7) & ~7
                body = body[:name_at] + name + bytes(size - name_at - len(name))
                struct.pack_into("<I", body, 4, size)
        out += body
        off += struct.unpack_from("<I", data, off + 4)[0]
    for path in extra:
        name = path.encode() + b"\0"
        size = (24 + len(name) + 7) & ~7
        out += struct.pack("<IIIIII", 0xc, size, 24, 2, 0x10000, 0x10000) + name + bytes(size - 24 - len(name))
    struct.pack_into("<I", data, 16, ncmds + len(extra))
    if 32 + len(out) > first:
        raise ValueError("Mach-O 头后零填充放不下新的依赖路径")
    data[32:32 + max(len(out), sizeofcmds)] = out + bytes(max(0, sizeofcmds - len(out)))
    struct.pack_into("<I", data, 20, len(out))
    return data


def replace_cstring(binary, old, new):
    """原地换一个 C 串（新串不长于旧串，补 NUL）；必须恰好一处。"""
    data = binary.read_bytes()
    if data.count(old) != 1 or len(new) > len(old):
        raise ValueError(f"{binary.name}: {old!r} 出现 {data.count(old)} 次")
    binary.write_bytes(data.replace(old, new.ljust(len(old), b"\0")))


def retarget_plist(path):
    raw = path.read_bytes()
    fmt = plistlib.FMT_BINARY if raw.startswith(b"bplist") else plistlib.FMT_XML
    info = plistlib.loads(raw)
    for key in ("UIDeviceFamily", "UIRequiredDeviceCapabilities", "MinimumOSVersion"):
        info.pop(key, None)
    info.update(CFBundleSupportedPlatforms=["MacOSX"], DTPlatformName="macosx", LSMinimumSystemVersion="12.0")
    path.write_bytes(plistlib.dumps(info, fmt=fmt))


def entitlements(binary):
    out = subprocess.run(["codesign", "-d", "--entitlements", ":-", str(binary)],
                         capture_output=True).stdout
    return out if out.strip().startswith(b"<?xml") else None


def sign(binary, entitlements=None, identifier=None):
    args = ["codesign", "-s", "-", "-f", "--pagesize", "4096", "--digest-algorithm=sha256"]
    if identifier:
        args += ["-i", identifier]
    if entitlements:
        ent = binary.with_name(binary.name + ".entitlements")
        ent.write_bytes(entitlements)
        args += ["--entitlements", str(ent)]
    subprocess.run([*args, str(binary)], check=True, capture_output=True)
    info = subprocess.run(["codesign", "-dvvv", str(binary)], capture_output=True, text=True).stderr
    return re.search(r"CDHash=([0-9a-f]{40})", info).group(1)


def insert_weak_dylib(data, path, name):
    """给（已取 arm64e 薄切片的）Mach-O 插一条弱依赖 LC_LOAD_WEAK_DYLIB → path。
    原地利用加载命令区后的零填充，不改文件大小；随后 macho_rewrite 重算签名。
    弱依赖：dylib 缺失时程序照常启动，只是不被改写。已插过则跳过（缓存层补打时幂等）。"""
    if path.encode() in data:
        return
    if struct.unpack_from("<I", data, 0)[0] != 0xFEEDFACF:
        raise ValueError(f"{name} 不是 64 位薄 Mach-O")
    ncmds, sizeofcmds = struct.unpack_from("<II", data, 16)
    p, min_sect = 32, None
    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from("<II", data, p)
        if cmd == LC_SEGMENT_64:
            nsects, = struct.unpack_from("<I", data, p + 64)
            sp = p + 72
            for _s in range(nsects):
                soff, = struct.unpack_from("<I", data, sp + 48)
                ssize, = struct.unpack_from("<Q", data, sp + 40)
                if ssize and soff:
                    min_sect = soff if min_sect is None else min(min_sect, soff)
                sp += 80
        p += cmdsize
    raw = path.encode() + b"\0"
    cmdsize = (24 + len(raw) + 7) & ~7
    if min_sect is None or min_sect - p < cmdsize:
        raise ValueError(f"{name} 头部零填充不足（可用 {min_sect - p if min_sect else 0}，需 {cmdsize}）")
    data[p:p + cmdsize] = struct.pack("<IIIIII", LC_LOAD_WEAK_DYLIB, cmdsize, 24, 0, 0, 0) + \
        raw + b"\0" * (cmdsize - 24 - len(raw))
    struct.pack_into("<II", data, 16, ncmds + 1, sizeofcmds + cmdsize)
