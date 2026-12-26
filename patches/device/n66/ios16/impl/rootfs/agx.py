"""从同版 J71sAP 的 OS 和 SystemOS 生成独立的 AGXMetalA9 插件。"""
import hashlib
from pathlib import Path
import shutil
import subprocess
import tempfile
from uuid import uuid4

from patches.device.s8000.ios16.impl.rootfs.cryptexes import check_mount
from patches.device.s8000.ios16.impl.rootfs.images import mount_image

PATCH_ID = "rootfs.n66_agx"
NAME = "AGXMetalA9"
BUNDLE = NAME + ".bundle"
EXT = "/System/Library/Extensions"
LIB = f"{EXT}/{BUNDLE}/{NAME}"
SHA256 = "360c0344b76b0d88679288e8f10f53845d4e9872de77b6ae8959733f7acf3369"
CDHASH = "1b385d6779dca702ab07c965c23fec1c7292f381"
RESOURCES = "10ad0b6a04419768baf1265d2442640457701a05048961f9df85f1e23e1e8d46"


def _resources(bundle, exclude):
    files = sorted(p for p in bundle.iterdir() if p.name != exclude)
    digest = hashlib.sha256()
    for path in files:
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"插件内有非普通文件：{path}")
        digest.update(path.name.encode() + b"\0" + hashlib.sha256(path.read_bytes()).digest())
    if digest.hexdigest() != RESOURCES:
        raise ValueError("AGXMetalA9 资源与 J71sAP 20H392 不符")
    return files


def verify(bundle):
    binary = bundle / NAME
    if (bundle.is_symlink() or binary.is_symlink() or not binary.is_file()
            or hashlib.sha256(binary.read_bytes()).hexdigest() != SHA256):
        raise ValueError(f"AGXMetalA9 执行文件与目标版本不符：{binary}")
    return sorted([binary, *_resources(bundle, NAME)])


def _derive(cache, target_cache, work):
    from patches.lib.dsc_derive.toolchain import setup
    setup()
    from patches.lib.dsc_derive import derive
    from patches.lib.dsc_derive.cache import CacheIndex
    from patches.device.t7000.ios16.impl.rootfs import agx

    tool = agx._extractor(work)
    with CacheIndex(cache) as source, CacheIndex(target_cache) as target:
        if (source.cache.inventory()["files"][0]["uuid"] != "9bec380a-3e28-39a3-83f7-d8c838a356f9"
                or target.cache.inventory()["files"][0]["uuid"] != "6cc69d47-36f1-32a1-ae28-afed14bd6e23"):
            raise ValueError("J71sAP 或 D21AP 的 SystemOS 缓存版本不符")
        if LIB in target.images or not set(source.images[LIB].dependencies) <= target.images.keys():
            raise ValueError("D21AP 已包含 AGXMetalA9 或缺少其依赖")
        extracted = derive.extract(cache, tool, LIB, work / "extracted")
        plan = agx._plan_got(extracted, source)
        # 仅此版本的 ObjC 元数据中有 25 对相邻的 32 位整数，合读为指针
        # 时会落在 InputTranscoder 的异常表，产生错误的跨库绑定。
        entry = derive.build_one(LIB, extracted, work / "libraries", work, source, target,
                                 derive.Resolver(source),
                                 scalar_values={0x200000001, 0x200000010, 0x200000018, 0x200000020})
    binary = work / "libraries" / LIB.lstrip("/")
    _, slots = agx._apply_got(binary, plan)
    agx._rename_binds(binary, plan, slots)
    if entry["binding_records"] != 985 or len(slots) != 330 or agx._check_binds(binary, plan, slots):
        raise ValueError("A9 外部符号或 GOT 槽位不符")
    derive.check_layout(binary)
    subprocess.run(["codesign", "-s", "-", "-f", "--identifier", "com.apple.AGXMetalA9",
                    "--pagesize", "16384", "--digest-algorithm=sha256", str(binary)], check=True)
    subprocess.run(["codesign", "--verify", str(binary)], check=True)
    return binary


def prepare(ctx):
    from patches.lib.dsc_derive.cache import CACHE

    if ctx.t["name"] != "n66-ios16" or ctx.t["build"] != "20H392":
        raise ValueError("仅支持 n66-ios16 20H392")
    root = Path(ctx.derived_root) / "agx"
    dest = root / BUNDLE
    if dest.exists() or dest.is_symlink():
        verify(dest)
        return dest
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root) as folder:
        work = Path(folder)
        bundle = work / BUNDLE
        bundle.mkdir(mode=0o755)
        stock = mount_image(ctx, "j71s_os") / EXT.lstrip("/") / BUNDLE
        for resource in _resources(stock, "_CodeSignature"):
            shutil.copyfile(resource, bundle / resource.name)
            (bundle / resource.name).chmod(0o644)
        binary = _derive(mount_image(ctx, "j71s_cryptex_os") / CACHE,
                         mount_image(ctx, "cryptex_os") / CACHE, work)
        binary.rename(bundle / NAME)
        (bundle / NAME).chmod(0o755)
        verify(bundle)
        bundle.rename(dest)
    return dest


def _compare(rd, dest, files):
    names = rd.sh(f"test -d {dest} && test ! -L {dest} && cd {dest} && LC_ALL=C ls -1A")
    if names.decode().splitlines() != [p.name for p in files]:
        raise ValueError(f"插件目录文件清单不符，保留原内容：{dest}")
    # 文件名已由固定摘要核对。分隔出每个文件的长度，避免相邻文件边界移动仍通过。
    content = rd.sh(f"cd {dest} && test -x {NAME} && for f in " + " ".join(p.name for p in files)
                    + '; do test ! -L "$f" && test -f "$f" && /usr/bin/stat -f "%z" "$f" '
                      '&& cat "$f" || exit 1; done')
    expected = b"".join(str(p.stat().st_size).encode() + b"\n" + p.read_bytes() for p in files)
    if content != expected:
        raise ValueError(f"插件回读不符，保留原内容：{dest}")


def deploy(ctx, bundle):
    files = verify(bundle)
    check_mount(ctx)
    rd = ctx.ssh
    parent = "/mnt6" + EXT
    dest = f"{parent}/{BUNDLE}"
    rd.sh(" && ".join(f"test -d {p} && test ! -L {p}" for p in
                      ("/mnt6/System", "/mnt6/System/Library", parent, parent + "/AGXMetalA11.bundle")))
    if rd.sh(f"if test -e {dest} || test -L {dest}; then echo yes; fi").strip():
        _compare(rd, dest, files)
        return False
    tmp = f"{parent}/.refract-agx-{uuid4().hex}"
    rd.sh(f"mkdir -m 755 {tmp}")
    try:
        rd.deploy_path(str(bundle), tmp, uid=0, gid=0)
        rd.sh(f"chmod 755 {tmp} {tmp}/{NAME}")
        _compare(rd, tmp, files)
        rd.sh(f"test ! -e {dest} && test ! -L {dest} && mv {tmp} {dest} && sync")
    finally:
        rd.sh(f"rm -rf {tmp}", check=False)
    return True
