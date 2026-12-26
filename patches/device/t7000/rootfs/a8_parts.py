"""iPhone 6s Plus 的镜像没带的 A8 部件，从同版本 iPad mini 4 镜像补。

共享缓存里的库派生成独立库；OpenGL 驱动、相机校准表、运动协处理器的程序和固件在盘上是独立文件，原样复制。
13 的着色器编译器服务也只有 iPad 镜像带，14 起两边都有。
"""
import hashlib
import json
from multiprocessing import get_context
from pathlib import Path
import plistlib
import shutil

from core.patch import Patch

DRIVER = "System/Library/Extensions/AGXMetalA8.bundle"
COMPILER = "System/Library/PrivateFrameworks/AGXCompilerConnection.framework"
LIBRARIES = (
    f"/{DRIVER}/AGXMetalA8",
    f"/{COMPILER}/AGXCompilerConnection",
    "/System/Library/VideoDecoders/H264H6.videodecoder",
    "/System/Library/VideoDecoders/MP4VH6.videodecoder",
    "/System/Library/VideoProcessors/SIS.videoprocessor",
)
OSCARD = "System/Library/LaunchDaemons/com.apple.oscard.plist"
COPIES = (DRIVER, COMPILER, "System/Library/Extensions/AGXGLDriver.bundle",
          "System/Library/PrivateFrameworks/H6ISPServices.framework/adc-athena.bin.gz",
          "usr/libexec/oscard", OSCARD, "usr/standalone/firmware/oscar")

_job = None


def _run(library):
    return _job(library)


def _stamp(source, target):
    from patches.lib.userland.dsc_derive import derive
    digest = hashlib.sha256(Path(__file__).read_bytes() + str(derive.VERSION).encode())
    for cache in (source, target):
        with open(cache, "rb") as stream:
            digest.update(stream.read(104))                      # 缓存头含 UUID
    return digest.hexdigest()


def build(ctx):
    """返回产物根目录，里面按系统卷的相对路径摆好。输入没变就用上次的。"""
    from patches.lib.userland.dsc_derive.toolchain import setup
    setup()
    from patches.lib.userland.dsc_derive import derive
    from patches.lib.userland.dsc_derive.cache import CACHE, CacheIndex

    pad, phone = Path(ctx.mount_rootfs("j96")), Path(ctx.mount_userland())
    work = Path(ctx.wk("a8-parts"))
    out, receipt = work / "root", work / "build.json"
    stamp = _stamp(pad / CACHE, phone / CACHE)
    if receipt.is_file() and json.loads(receipt.read_text()) == stamp:
        return out
    shutil.rmtree(work, ignore_errors=True)
    out.mkdir(parents=True)
    for relative in COPIES:
        source, target = pad / relative, out / relative
        if (phone / relative).exists() or not source.exists():
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        # 库是新派生的，原来的资源封印对不上，不带
        ignore = shutil.ignore_patterns("_CodeSignature") if relative == DRIVER else None
        shutil.copytree(source, target, symlinks=True, ignore=ignore) if source.is_dir() else shutil.copy2(source, target)
    tool = derive.extractor(work)
    with CacheIndex(pad / CACHE) as source, CacheIndex(phone / CACHE) as target:
        resolver = derive.Resolver(source)
        libraries = [x for x in LIBRARIES if x in source.images and x not in target.images]

        def one(library):
            stage = work / "stage" / Path(library).name
            extracted = derive.extract(pad / CACHE, tool, library, stage / "extracted")
            entry = derive.build_one(library, extracted, stage / "out", stage, source, target, resolver)
            if entry["branches_skipped"] or entry["foreign_pages_skipped"]:
                raise ValueError(f"{library}: 还有没修的镜像外引用 "
                                 f"{entry['branches_skipped'][:3]} {entry['foreign_pages_skipped'][:3]}")
            dest = out / library.lstrip("/")
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(stage / "out" / library.lstrip("/"), dest)

        global _job
        _job = one
        with get_context("fork").Pool(len(libraries)) as pool:
            pool.map(_run, libraries, chunksize=1)
    shutil.rmtree(work / "stage")
    shutil.rmtree(work / "extractor", ignore_errors=True)
    receipt.write_text(json.dumps(stamp))
    return out


def prepare(ctx):
    return build(ctx)


def machos(ctx):
    root = build(ctx)
    from patches.lib.userland.dsc_derive.macho import is_macho
    return sorted(str(p) for p in root.rglob("*") if p.is_file() and not p.is_symlink() and is_macho(p))


def launchd_path(ctx):
    return ("System/Library/Caches/com.apple.xpc.launchd/mrm.plist" if ctx.t["version"] == "ios13"
            else "System/Library/xpc/launchd.plist")


def launchd_transform(ctx, cache):
    """登记搬来的守护进程和库（库附带的 XPC 服务按库的路径查），内容取 iPad 镜像的缓存。"""
    pad = plistlib.loads((Path(ctx.mount_rootfs("j96")) / launchd_path(ctx)).read_bytes())
    for section, entries in cache.items():
        if isinstance(entries, dict):
            entries.update({key: value for key, value in pad[section].items()
                            if key not in entries and key in ("/" + OSCARD, *LIBRARIES)})
    return cache


def deploy(ctx, mnt="/mnt6"):
    root, session = build(ctx), ctx.ssh
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        relative = path.relative_to(root).as_posix()
        session.deploy_path(str(path), f"{mnt}/{relative}", uid=0, gid=0)


class A8Parts(Patch):
    id = "rootfs.a8_parts"
    layer = "rootfs"
    role = "overlay"
    versions = ("ios13", "ios14", "ios15")
    requires = ("rootfs.base_stream", "rootfs.launchd_cache")
    donors = ("j96",)
    note = "iPhone 镜像缺的 A8 部件：GPU、H.264/MPEG-4 解码、防抖、相机校准、运动协处理器"

    def signing_inputs(self, ctx):
        return dict(paths=machos(ctx), cache_plans=[])

    def apply(self, ctx, art=None):
        ctx.ssh.mount(ctx.t["mounts"]["system_b"], "/mnt6")
        deploy(ctx)
        ctx.ssh.sync()
