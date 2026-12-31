"""iOS 二进制搬到 macOS 用户态：LC_BUILD_VERSION 改平台、依赖改成 macOS 路径、Info.plist 平台键、4K 页 ad-hoc 重签。"""
import plistlib
import struct
import subprocess

from patches.lib.userland import macho_patch

LC_BUILD_VERSION, PLATFORM_IOS, PLATFORM_MACOS = 0x32, 2, 1
LC_LOAD_WEAK_DYLIB, LC_SEGMENT_64 = 0x80000018, 0x19
MACOS_MIN, MACOS_SDK = 0x000c0000, 0x000c0600          # 12.0 / 12.6

MAC_PATHS = {
    "/System/Library/Frameworks/OpenGLES.framework/libCoreFSCache.dylib":
        "/System/Library/Frameworks/OpenGL.framework/Versions/A/Libraries/libCoreFSCache.dylib",
}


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


def mac_path(path, target, own):
    """iOS 库路径 → macOS 上对应的路径。own 是自己带过去的库，target 是 macOS 有的库。"""
    if path in own or path in target:
        return path
    if path in MAC_PATHS:
        return MAC_PATHS[path]
    directory, name = path.rsplit("/", 1)
    if directory.endswith(".framework"):
        for version in "AC":
            candidate = f"{directory}/Versions/{version}/{name}"
            if candidate in target:
                return candidate
    raise ValueError(f"macOS 没有 {path} 的对应库")


def retarget(binary, mapping, extra=(), minimum=MACOS_MIN):
    """LC_BUILD_VERSION iOS → macOS（minimum，默认 12.0）；依赖改成 macOS 路径，extra 追加为新依赖。"""
    subprocess.run(["codesign", "--remove-signature", str(binary)], check=True, capture_output=True)
    data = bytearray(binary.read_bytes())
    ncmds, = struct.unpack_from("<I", data, 16)
    off, hits = 32, 0
    for _ in range(ncmds):
        cmd, size = struct.unpack_from("<II", data, off)
        if cmd == LC_BUILD_VERSION:
            if struct.unpack_from("<I", data, off + 8)[0] != PLATFORM_IOS:
                raise ValueError(f"{binary.name} LC_BUILD_VERSION 不是 iOS")
            struct.pack_into("<III", data, off + 8, PLATFORM_MACOS, minimum, MACOS_SDK)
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
    ent = None
    if entitlements:
        ent = binary.with_name(binary.name + ".entitlements")
        ent.write_bytes(entitlements)
    macho_patch.sign(binary, *macho_patch.PAGE_4K, *macho_patch.SHA256, entitlements=ent, identifier=identifier)
    if ent:
        ent.unlink()
    return macho_patch.cdhash(binary)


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


def _uleb(value):
    out = bytearray()
    while True:
        byte = value & 0x7f
        value >>= 7
        out.append(byte | (0x80 if value else 0))
        if not value:
            return bytes(out)


def _export_trie(entries):
    """entries：{符号名: 相对 __TEXT 起点的偏移} → dyld 导出 trie（前缀合并，偏移不动点迭代）。"""
    def build(prefix_names):
        # 节点：(终结项偏移或 None, [(边, 子节点)])
        names = sorted(prefix_names)
        node = {"value": None, "children": []}
        groups = {}
        for name in names:
            if name == "":
                node["value"] = prefix_names[""]
            else:
                groups.setdefault(name[0], {})[name] = prefix_names[name]
        for key in sorted(groups):
            group = groups[key]
            common = min(group)
            for other in group:
                while not other.startswith(common):
                    common = common[:-1]
            node["children"].append((common, build({n[len(common):]: v for n, v in group.items()})))
        return node

    root = build(dict(entries))
    nodes = []

    def flatten(node):
        nodes.append(node)
        for _, child in node["children"]:
            flatten(child)
    flatten(root)
    for node in nodes:
        node["offset"] = 0
    while True:
        offset = 0
        changed = False
        blobs = []
        for node in nodes:
            if node["offset"] != offset:
                node["offset"], changed = offset, True
            terminal = b"" if node["value"] is None else _uleb(0) + _uleb(node["value"])
            blob = _uleb(len(terminal)) + terminal + bytes([len(node["children"])])
            for edge, child in node["children"]:
                blob += edge.encode() + b"\0" + _uleb(child["offset"])
            blobs.append(blob)
            offset += len(blob)
        if not changed:
            return b"".join(blobs)


def add_exports(binary, names):
    """给没有去签名之后的薄 Mach-O 重写导出表：names 里的符号（含本地符号）全部导出。
    新 trie 放在 __LINKEDIT 末尾（原位置放不下），更新 LC_DYLD_EXPORTS_TRIE / LC_DYLD_INFO 与 __LINKEDIT 大小。
    必须在 retarget（去签名）之后、sign 之前调用。"""
    data = bytearray(binary.read_bytes())
    ncmds, = struct.unpack_from("<I", data, 16)
    off, text_vm, linkedit, trie, symtab = 32, None, None, None, None
    for _ in range(ncmds):
        cmd, size = struct.unpack_from("<II", data, off)
        if cmd == LC_SEGMENT_64:
            name = data[off + 8:off + 24].split(b"\0")[0]
            if name == b"__TEXT":
                text_vm, = struct.unpack_from("<Q", data, off + 24)
            elif name == b"__LINKEDIT":
                linkedit = off
        elif cmd == 0x80000033:
            trie = (off + 8, 0)                       # dataoff / datasize 的位置
        elif cmd in (0x22, 0x80000022):
            trie = (off + 40, 1)                      # export_off / export_size
        elif cmd == 0x2:
            symtab = off
        elif cmd == 0x1d:
            raise ValueError(f"{binary.name} 仍带签名，先去签名")
        off += size
    if None in (text_vm, linkedit, trie, symtab):
        raise ValueError(f"{binary.name} 缺 __TEXT / __LINKEDIT / 导出表 / 符号表")
    symoff, nsyms, stroff, strsize = struct.unpack_from("<IIII", data, symtab + 8)
    wanted = {name: None for name in names}
    for i in range(nsyms):
        strx, kind, sect, desc, value = struct.unpack_from("<IBBHQ", data, symoff + 16 * i)
        if sect == 0 or kind & 0xe0:
            continue
        end = data.index(b"\0", stroff + strx)
        name = data[stroff + strx:end].decode()
        if name in wanted:
            wanted[name] = value - text_vm
    missing = [n for n, v in wanted.items() if v is None]
    if missing:
        raise ValueError(f"{binary.name} 符号表里没有 {missing}")
    blob = _export_trie(wanted)
    old_at, kind = trie
    old_off, old_size = struct.unpack_from("<II", data, old_at)
    seg_off, seg_size = struct.unpack_from("<QQ", data, linkedit + 40)
    if seg_off + seg_size != len(data):
        raise ValueError(f"{binary.name} __LINKEDIT 不在文件末尾，不能追加导出表")
    data += b"\0" * (-len(data) % 8)
    new_off = len(data)
    data += blob + b"\0" * (-len(blob) % 8)
    data[old_off:old_off + old_size] = b"\0" * old_size
    struct.pack_into("<II", data, old_at, new_off, len(blob))
    struct.pack_into("<Q", data, linkedit + 48, len(data) - seg_off)                      # filesize
    vm_size, = struct.unpack_from("<Q", data, linkedit + 32)
    struct.pack_into("<Q", data, linkedit + 32, max(vm_size, (len(data) - seg_off + 0x3fff) & ~0x3fff))
    binary.write_bytes(data)
