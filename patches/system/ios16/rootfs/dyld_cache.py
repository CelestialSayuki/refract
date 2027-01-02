"""共享缓存：写入各步骤给出的改动（cache_edits），按 4K 页重签后写回 System。

16 的缓存按 16K 页签名（CodeDirectory pageSize = 14），A7～A8X 的内核是 4K 页，cs_validate_codedirectory 只认 12 或 PAGE_SHIFT，
F_ADDFILESIGS 回 EBADEXEC，dyld 用不了缓存。所以每个子缓存的 CodeDirectory 都改成 4K 页重算哈希（ad-hoc，requirements / CMS 原样），
部署只写有区别的部分（子缓存共约 3 GB）。
.symbols 只供符号化，dyld 不加载，System 上不放（约 590 MB）。
"""
import hashlib
import struct
import tempfile

from core.patch import Patch, select
from patches.lib.userland import arm64e
from patches.lib.userland.dsc_derive.toolchain import setup
from patches.system.ios16.rootfs.common import record, recorded, source, system

DYLD = "System/Library/Caches/com.apple.dyld"
DIR = "private/preboot/Cryptexes/OS/" + DYLD
PAGE, BLOCK = 1 << 12, 0x4000


def collect(ctx, src):
    setup()
    from patches.lib.userland.dsc_derive.cache import CacheIndex
    with CacheIndex(src.shared_cache) as cache:
        return [edit for step in select(ctx.t)["rootfs"] for edit in step.cache_edits(ctx, cache)]


def located(data, edits):
    """落在这个子缓存映射里的改动 [(文件偏移, 原字节, 新字节)]。"""
    offset, count = struct.unpack_from("<II", data, 0x10)
    maps = [struct.unpack_from("<QQQ", data, offset + 32 * i) for i in range(count)]
    return [(start + at - address, old, new) for at, old, new in edits
            for address, size, start in maps if address <= at and at + len(old) <= address + size]


def resign(data, name):
    """原地换成 4K 页签名，返回新 cdhash。改动要先写进 data。"""
    off, size = struct.unpack_from("<QQ", data, 0x28)
    if off + size != len(data):
        raise ValueError(f"{name}: 签名不在文件末尾")

    def hash_pages(new_size):
        struct.pack_into("<Q", data, 0x30, new_size)
        return [hashlib.sha256(data[p:min(p + PAGE, off)]).digest() for p in range(0, off, PAGE)]
    data[off:], cdhash = arm64e.dsc_signature(bytes(data[off:]), off, PAGE.bit_length() - 1, name, hash_pages)
    return cdhash


def subcaches(src):
    return [path for path in sorted((src.image("cryptex_os") / DYLD).glob("dyld_shared_cache_arm64*")) if not path.name.endswith(".symbols")]


def build(src, edits):
    """全部子缓存 → dyld4k/（改动 + 4K 页签名），记下 cdhash。"""
    src.dyld4k.mkdir(parents=True, exist_ok=True)
    rows, done = [], 0
    for path in sorted((src.image("cryptex_os") / DYLD).glob("dyld_shared_cache_arm64*")):
        data = bytearray(path.read_bytes())
        for at, old, new in located(data, edits):
            if data[at:at + len(old)] != old:
                raise ValueError(f"{path.name} {at:#x}: 内容不是预期的原值")
            data[at:at + len(new)] = new
            done += 1
        rows.append(resign(data, path.name).hex())
        (src.dyld4k / path.name).write_bytes(data)
    if not rows or done != len(edits):
        raise ValueError(f"共享缓存有 {len(edits)} 处改动，只写进 {done} 处，共 {len(rows)} 个子缓存")
    record(src, "dyld_cache", rows)
    return len(rows)


def prepare(ctx, src):
    """在电脑上改好、重签全部子缓存，返回 {卷内路径: 本地文件}，供写系统时直接带上。"""
    edits = collect(ctx, src)
    build(src, edits)
    ctx.dyld_built = edits
    return {f"{DIR}/{path.name}": str(src.dyld4k / path.name) for path in subcaches(src)}


def _written(rd, remote, header, data, offset, edits):
    """设备上是不是已经是这一份：改动、签名长度、文件长度、整段签名（里面是每一页的哈希）都相同。"""
    return (header[0x28:0x38] == data[0x28:0x38]
            and int(rd.sh(f'ls -l "{remote}"').split()[4]) == len(data)
            and all(rd.read_range(remote, at, len(new)) == new for at, _, new in edits)
            and rd.sh(f'dd if="{remote}" bs={BLOCK} skip={offset // BLOCK} 2>/dev/null') == data[offset:])


def deploy(rd, mnt, src, edits, stale=()):
    """stale：写系统时带上了、现在不要的改动 [(地址, 设备上的, 改回的)]。"""
    rd.sh(f'rm -f "{mnt}/{DIR}/dyld_shared_cache_arm64.symbols"')
    # 按 cryptex 原版的子缓存清单写回；dyld4k/ 里可能混着分析工具留下的文件（如 ipsw 的 .a2s）
    for path in subcaches(src):
        name, remote = path.name, f"{mnt}/{DIR}/{path.name}"
        data = (src.dyld4k / name).read_bytes()
        offset, _ = struct.unpack_from("<QQ", data, 0x28)
        old = rd.read_range(remote, 0, 0x38)
        if old[:0x28] != data[:0x28] or struct.unpack_from("<Q", old, 0x28)[0] != offset:
            raise ValueError(f"{name}: 设备上的文件和本地原件对不上")
        writes = [*located(data, stale), *located(data, edits)]
        if _written(rd, remote, old, data, offset, writes if stale else located(data, edits)):
            print(f"{name} 没变", flush=True)
            continue
        for at, _, new in writes:
            rd.write_range(remote, at, new)
            if rd.read_range(remote, at, len(new)) != new:
                raise ValueError(f"{name} {at:#x}: 改动写回校验失败")
        with tempfile.NamedTemporaryFile() as tmp:
            tmp.write(data[offset:])
            tmp.flush()
            rd.deploy_path(tmp.name, f"{mnt}/.dsc.sig")
        rd.sh(f'dd if={mnt}/.dsc.sig of="{remote}" bs={BLOCK} seek={offset // BLOCK} conv=notrunc 2>/dev/null && rm {mnt}/.dsc.sig')
        rd.write_range(remote, 0x30, data[0x30:0x38])
        length = int(rd.sh(f'ls -l "{remote}"').split()[4])
        if rd.read_range(remote, 0x28, 0x10) != data[0x28:0x38] or length != len(data):
            raise ValueError(f"{name}: 写回校验失败")
        print(f"{name} ok", flush=True)
    rd.sh("sync")


class DyldCache(Patch):
    id = "rootfs.dyld_cache"
    layer = "rootfs"
    role = "overlay"
    requires = ("rootfs.base_stream",)
    resumable = False            # 别的步骤改了内容也要重写
    note = "写入各步骤对共享缓存的改动，换成 4K 页签名"

    def signing_inputs(self, ctx):
        return recorded(ctx, "dyld_cache")

    def replaces(self, ctx):
        return (f"{DIR}/dyld_shared_cache_arm64.symbols",)

    def apply(self, ctx, art=None):
        src = source(ctx)
        edits = collect(ctx, src)
        prebuilt = getattr(ctx, "dyld_built", None)        # 写系统时做过，改动没变就不重做
        stale = [] if prebuilt is None else [(at, new, old) for at, old, new in set(prebuilt) - set(edits)]
        same = prebuilt is not None and set(prebuilt) == set(edits)
        ctx.patch_reports[self.id] = dict(subcaches=len(subcaches(src)) if same else build(src, edits))
        deploy(ctx.ssh, system(ctx), src, edits, stale)
