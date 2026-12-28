"""launchd 的任务缓存：launchd 只启动缓存里列出的任务，不扫描目录。以系统自带的为底，各步骤用 launchd_edit 增删，重做分离签名。"""
from pathlib import Path
import plistlib

from core.patch import Patch, select
from patches.lib.userland import macho_patch


def path(ctx):
    return ("System/Library/Caches/com.apple.xpc.launchd/mrm.plist" if ctx.t["version"] == "ios13"
            else "System/Library/xpc/launchd.plist")


def build(ctx):
    """返回 (缓存, 分离签名) 两个文件。"""
    if not hasattr(ctx, "_launchd_cache"):
        cache = plistlib.loads((Path(ctx.mount_userland()) / path(ctx)).read_bytes())
        for step in select(ctx.t)["rootfs"]:
            step.launchd_edit(ctx, cache)
        plist = Path(ctx.wk("launchd-cache")) / Path(path(ctx)).name
        plist.parent.mkdir(parents=True, exist_ok=True)
        plist.write_bytes(plistlib.dumps(cache, fmt=plistlib.FMT_BINARY))
        ctx._launchd_cache = str(plist), macho_patch.sign_detached(plist)
    return ctx._launchd_cache


class LaunchdCache(Patch):
    id = "rootfs.launchd_cache"
    layer = "rootfs"
    role = "overlay"
    versions = ("ios13", "ios14", "ios15", "ios16")
    requires = ("rootfs.base_stream",)
    resumable = False            # 别的步骤改了内容也要重写
    note = "launchd 任务缓存：写入各步骤增删的任务"

    def signing_inputs(self, ctx):
        return {"detached": [build(ctx)]}

    def apply(self, ctx, art=None):
        ssh, target = ctx.ssh, "/mnt6/" + path(ctx)
        ssh.mount(ctx.t["mounts"]["system_b"], "/mnt6")
        for source, dest in zip(build(ctx), (target, target + ".sig")):
            ssh.deploy_path(source, dest)
            # 属主照原来那份：13 是 0:80，之后是 0:0
            ssh.sh(f'chmod 644 "{dest}" && /usr/sbin/chown {"0:80" if ctx.t["version"] == "ios13" else "0:0"} "{dest}"')
        ssh.sync()
