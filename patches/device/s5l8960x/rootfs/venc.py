"""A7 的 H.264 硬件编码器：12.5.8 的 H264H4.videoencoder 抽成独立库放进 13.7。

13.7 只带 H264H7（要内核的 AppleAVE，A8 起），A7 上注册不上，avc1 只剩 VideoProcessing 的直通编码器（评分 -1）。
直通编码器取属性表时再按 avc1 挑编码器，挑回自己，dispatch_once 递归自锁，一录像 mediaserverd 就崩。
13 的 VideoToolbox 仍按写死的路径加载 H264H4.videoencoder 并调 H264H4EncoderRegister（评分 0，排在直通前面），放回原路径即可。
编码器类版本 12 / 13 都是 2、虚表同形，用到的符号 13 里都在；内核端是同一版 12.5.8 的 AppleVXE380。
解码不用动：13 自带的 H264H6.videodecoder 仍支持 A7 的 AppleVXD393。
"""
import hashlib
import json
from pathlib import Path
import shutil

from core import log
from core.patch import Patch

CACHE = "System/Library/Caches/com.apple.dyld/dyld_shared_cache_arm64"
ENCODER = "System/Library/VideoEncoders/H264H4.videoencoder"


def _stamp(*caches):
    from patches.lib.userland.dsc_derive import derive
    digest = hashlib.sha256(Path(__file__).read_bytes())
    for path in sorted(Path(derive.__file__).parent.rglob("*.py")):
        digest.update(path.read_bytes())
    for cache in caches:
        with open(cache, "rb") as stream:
            digest.update(stream.read(104))                      # 缓存头含 UUID
    return digest.hexdigest()


def build(ctx):
    """返回产物根目录，里面按系统卷的相对路径摆好。输入没变就直接用上次的。"""
    from patches.lib.userland.dsc_derive.toolchain import setup
    setup()
    from patches.lib.userland.dsc_derive import derive
    from patches.lib.userland.dsc_derive.cache import CacheIndex

    native, system = Path(ctx.mount_rootfs(ctx.native)), Path(ctx.mount_rootfs("j96"))
    work, out = Path(ctx.wk("venc")), Path(ctx.wk("venc")) / "root"
    stamp = _stamp(native / CACHE, system / CACHE)
    receipt = work / "build.json"
    if receipt.is_file() and json.loads(receipt.read_text()) == {"inputs": stamp}:
        return out
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)

    library, stage = f"/{ENCODER}", work / "stage"
    tool = derive.extractor(work)
    with CacheIndex(native / CACHE) as source, CacheIndex(system / CACHE) as target:
        extracted = derive.extract(native / CACHE, tool, library, stage / "extracted")
        entry = derive.build_one(library, extracted, out, stage, source, target, derive.Resolver(source))
    if entry["branches_skipped"] or entry["foreign_pages_skipped"]:
        log.die(f"{library}: 还有没修的镜像外引用 {str(entry['branches_skipped'])[:300]}")
    shutil.rmtree(stage)
    receipt.write_text(json.dumps({"inputs": stamp}))
    return out


class VideoEncoder(Patch):
    id = "rootfs.venc"
    versions = ("ios13", "ios14", "ios15")
    layer = "rootfs"
    role = "overlay"
    requires = ("rootfs.base_stream",)
    note = "12.5.8 的 A7 H.264 编码器放进 13.7（没有它一录像 mediaserverd 就崩）"

    def signing_inputs(self, ctx):
        return {"paths": [build(ctx) / ENCODER]}

    def apply(self, ctx, art=None):
        root, ssh, mount = build(ctx), ctx.ssh, "/mnt6"
        ssh.mount(ctx.t["mounts"]["system_b"], mount)
        dest = f"{mount}/{ENCODER}"
        ssh.deploy_path(str(root / ENCODER), dest)
        ssh.sh(f'/usr/sbin/chown 0:0 "{dest}" && chmod 755 "{dest}"')
        ssh.sync()
