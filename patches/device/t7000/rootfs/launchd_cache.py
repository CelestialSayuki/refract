"""13、14 的 launchd 任务缓存：以系统自带的为底，加上运动协处理器和 checkra1n 的任务，重做分离签名。"""
from pathlib import Path
import plistlib

from core.patch import Patch
from patches.shared.rootfs import checkra1n
from patches.device.t7000.rootfs import a8_parts
from patches.lib.userland import macho_patch


def build(ctx):
    if hasattr(ctx, "_launchd_cache"):
        return ctx._launchd_cache
    relative = a8_parts.launchd_path(ctx)
    cache = plistlib.loads((Path(ctx.mount_userland()) / relative).read_bytes())
    a8_parts.launchd_transform(ctx, cache)
    if "checkra1n" in ctx.t["features"]:
        cache["LaunchDaemons"].update(checkra1n.for_target(ctx)["daemons"])
    plist = Path(ctx.wk("launchd-cache")) / Path(relative).name
    plist.parent.mkdir(parents=True, exist_ok=True)
    plist.write_bytes(plistlib.dumps(cache, fmt=plistlib.FMT_BINARY))
    ctx._launchd_cache = {"plist": str(plist), "sig": macho_patch.sign_detached(plist)}
    return ctx._launchd_cache


class LaunchdCache(Patch):
    id = "rootfs.launchd_cache"
    layer = "rootfs"
    role = "overlay"
    versions = ("ios13", "ios14")
    requires = ("rootfs.base_stream",)
    note = "launchd 任务缓存：加运动协处理器和 checkra1n"

    def apply(self, ctx, art=None):
        cache, session = build(ctx), ctx.ssh
        session.mount(ctx.t["mounts"]["system_b"], "/mnt6")
        target = "/mnt6/" + a8_parts.launchd_path(ctx)
        for source, dest in ((cache["plist"], target), (cache["sig"], target + ".sig")):
            session.deploy_path(source, dest)
            # 属主照原来那份：13 是 0:80，14 是 0:0
            session.sh(f'chmod 644 "{dest}" && /usr/sbin/chown {"0:80" if ctx.t["version"] == "ios13" else "0:0"} "{dest}"')
        session.sync()
