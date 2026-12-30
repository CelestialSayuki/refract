"""Pinned downloads, safe streaming tar repack, existing arm64 tool extraction."""
from contextlib import contextmanager
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request

from core import log
from patches.jailbreak.palera1n.upstream import macho

HERE = Path(__file__).resolve().parent
REPO = next(p for p in HERE.parents if (p / "core" / "target.py").is_file())
# Pinned third-party downloads live in the cache, never in the build output tree.
DOWNLOADS = REPO / 'ipsw/cache/ios15-rootless'
PROFILE = HERE / 'rootless-sources.json'
ROOTFUL_PROFILE = HERE / 'rootful-sources.json'
J96_DYLD_CACHE = 'System/Library/Caches/com.apple.dyld/dyld_shared_cache_arm64'


def sha(path):
    # hashlib.file_digest is 3.11+; the supported floor is 3.10.
    digest = hashlib.sha256()
    with Path(path).open('rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest()


def write_json(path, data):
    Path(path).write_text(json.dumps(data, indent=2, ensure_ascii=False) + '\n')


def profile():
    return json.loads(PROFILE.read_text())


def native_inventory(ctx):
    """Userland dyld cache image names, read from ctx.mount_userland().

    Generated per build and written to ctx.wk('j96-dyld-images.json'); never a
    previous build's inventory. Returns (path, inventory).
    """
    import plistlib
    from core.dyld_cache import DyldCache
    root = Path(ctx.mount_userland())
    version = plistlib.loads((root / 'System/Library/CoreServices/SystemVersion.plist').read_bytes())
    if version.get('ProductBuildVersion') != '19H422':
        raise ValueError('J96 rootfs is not 19H422; cannot derive the native dyld inventory')
    with DyldCache(root / J96_DYLD_CACHE) as cache:
        images = sorted(cache.images)
    inventory = dict(build='19H422', source='j96-rootfs:' + J96_DYLD_CACHE,
                     image_count=len(images), images=images)
    path = Path(ctx.wk('j96-dyld-images.json'))
    write_json(path, inventory)
    return path, inventory

def _download(url, dest):
    request = urllib.request.Request(url, headers={'User-Agent': 'refract-rootless-offline/1'})
    try:
        with urllib.request.urlopen(request, timeout=60) as src, dest.open('wb') as dst:
            shutil.copyfileobj(src, dst)
    except OSError:
        # Some official CDN endpoints reject urllib's TLS/client fingerprint.
        subprocess.run(['curl', '-fsSL', '--connect-timeout', '15', '--max-time', '300',
                        '-o', str(dest), url], check=True)


def _carve_dmg(blob, want):
    """palera1n 的 macOS 可执行文件内嵌 binpack.dmg：按 koly 尾部切出，哈希对上才算。"""
    import struct
    at = blob.find(b'koly')
    while at >= 0:
        data_len = struct.unpack('>Q', blob[at + 0x20:at + 0x28])[0]
        xml_off, xml_len = struct.unpack('>QQ', blob[at + 0xd8:at + 0xe8])
        total = max(data_len, xml_off + xml_len) + 512
        image = blob[at + 512 - total:at + 512]
        if hashlib.sha256(image).hexdigest() == want:
            return image
        at = blob.find(b'koly', at + 4)
    return None


def fetch(sources=PROFILE):
    """补齐一份清单（PROFILE / ROOTFUL_PROFILE）里的上游包，返回清单的 artifacts。已有且哈希对得上的跳过；
    原地址下不到的从官方发布里内嵌的那份切出。先下到 .pending，对上固定 SHA-256 才改名。两份清单共用下载目录，同名的包 filename 不同。"""
    records = json.loads(Path(sources).read_text())['artifacts']
    DOWNLOADS.mkdir(parents=True, exist_ok=True)
    for record in records.values():
        path = DOWNLOADS / record['filename']
        if path.is_file() and sha(path) == record['sha256']:
            continue
        log.log(f"下载越狱上游包 {record['filename']}…")
        temp = path.with_name(path.name + '.pending')
        try:
            if not _fetched(record, temp):
                raise ValueError('无法获取固定哈希的上游包: ' + record['filename'])
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)
    _zstd()
    return records


def fetch_rootful():
    """rootful 要两份：binpack（工具、tweak 注入）在 rootless 那份清单里。"""
    fetch()
    fetch(ROOTFUL_PROFILE)


def _fetched(record, temp):
    try:
        _download(record['url'], temp)
        if sha(temp) == record['sha256']:
            return True
    except (OSError, subprocess.CalledProcessError):
        pass
    if not record.get('embedded_in'):
        return False
    try:
        _download(record['embedded_in'], temp)
        image = _carve_dmg(temp.read_bytes(), record['sha256'])
    except (OSError, subprocess.CalledProcessError):
        return False
    if image is not None:
        temp.write_bytes(image)
    return image is not None


class _ZstdReader:
    """Streaming `zstd -dc` reader; usable where a file-like source is expected."""

    def __init__(self, source):
        self.source = source
        self.proc = None
        self.spool = None

    def __enter__(self):
        exe = shutil.which('zstd')
        if exe is None:
            raise RuntimeError('需要 zstd 命令行工具（macOS: brew install zstd）')
        stdin = self.source
        try:
            stdin.fileno()
        except (AttributeError, OSError, io.UnsupportedOperation):
            self.spool = tempfile.TemporaryFile()
            shutil.copyfileobj(self.source, self.spool)
            self.spool.seek(0)
            stdin = self.spool
        self.proc = subprocess.Popen([exe, '-dc'], stdin=stdin, stdout=subprocess.PIPE)
        return self.proc.stdout

    def __exit__(self, exc_type, exc, tb):
        try:
            self.proc.stdout.close()
            if exc_type is not None:
                self.proc.kill()
            code = self.proc.wait()
        finally:
            if self.spool is not None:
                self.spool.close()
        if exc_type is None and code != 0:
            raise RuntimeError(f'zstd 解压失败（退出码 {code}）')
        return False


class _ZstdCLI:
    """Drop-in for the `zstandard` module surface used here: ZstdDecompressor().stream_reader()."""

    class ZstdDecompressor:
        def stream_reader(self, source):
            return _ZstdReader(source)


def _zstd(out=None):
    """Return the zstd decompressor backed by the host `zstd` CLI (no Python wheel, any arch)."""
    if shutil.which('zstd') is None:
        raise RuntimeError('需要 zstd 命令行工具（macOS: brew install zstd）')
    return _ZstdCLI


@contextmanager
def binpack_volume(out):
    """Local-host, read-only image only; never a device/SSH mount."""
    image = DOWNLOADS / 'binpack.dmg'
    if sha(image) != profile()['artifacts']['binpack']['sha256']:
        raise ValueError('untrusted binpack image')
    if sys.platform != 'darwin':
        sys.path.insert(0, str(REPO / 'tools/host'))
        from fetch_checkra1n_linux import extract_image
        with tempfile.TemporaryDirectory() as directory:
            extract_image(image, Path(directory) / 'volume')
            yield Path(directory) / 'volume'
        return
    point = out / 'mount-binpack'
    point.mkdir(exist_ok=True)
    if os.path.ismount(point):
        raise ValueError('detach a pre-existing binpack mount before reproducible preparation')
    subprocess.run(['hdiutil', 'attach', '-quiet', '-readonly', '-nobrowse', '-mountpoint',
                    str(point), str(image)], check=True)
    try:
        yield point
    finally:
        subprocess.run(['hdiutil', 'detach', '-quiet', str(point)], check=True)


def relative(name):
    path = PurePosixPath(name)
    if path.is_absolute() or '..' in path.parts:
        raise ValueError('unsafe tar member: ' + name)
    parts = path.parts
    if parts in ((), ('var',), ('var', 'jb')):
        return None
    if parts[:2] != ('var', 'jb'):
        raise ValueError('rootful/non-bootstrap tar member: ' + name)
    return '/'.join(parts[2:])


def ar_members(path):
    raw = Path(path).read_bytes()
    if raw[:8] != b'!<arch>\n':
        raise ValueError('not a Debian ar archive')
    cursor, result = 8, {}
    while cursor < len(raw):
        header = raw[cursor:cursor + 60]
        if len(header) != 60 or header[58:] != b'`\n':
            raise ValueError('invalid ar member')
        name = header[:16].decode().strip().rstrip('/')
        size = int(header[48:58])
        cursor += 60
        if cursor + size > len(raw): raise ValueError('truncated ar member')
        result[name] = raw[cursor:cursor + size]
        cursor += size + size % 2
    return result


def _archive(blob, zstd):
    if blob[:4] == b'\x28\xb5\x2f\xfd':
        with zstd.ZstdDecompressor().stream_reader(io.BytesIO(blob)) as src:
            blob = src.read()
    return tarfile.open(fileobj=io.BytesIO(blob), mode='r:*')


def tools(out):
    result = []
    with binpack_volume(out) as volume:
        for name in profile()['tools']:
            source = volume / name
            raw, facts = macho.inspect(source.read_bytes())
            path = out / 'support' / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(raw); path.chmod(0o755)
            result.append(dict(path=str(path), runtime_path='/var/jb/usr/libexec/refract-binpack/' + name,
                               sha256=sha(path), origin='binpack', **facts))
        notices = volume / 'usr/share/copyright'
        shutil.copytree(notices, out / 'licenses/binpack', dirs_exist_ok=True)
        refs = {}
        for name in profile()['reference_only']:
            path = volume / name
            refs[name] = dict(symlink=str(path.readlink())) if path.is_symlink() else dict(sha256=sha(path))
        refs['payload'] = dict(sha256=sha(volume / 'payload')) if (volume / 'payload').is_file() else None
        write_json(out / 'binpack-reference.json', refs)
    return result
