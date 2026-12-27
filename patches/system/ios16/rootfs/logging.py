"""设备端强化日志：开机把 os_log 开到 private_data:on + level:debug（只在 --with logging 时启用）。

排查相机 / 基带这类问题时，syslog 里的参数都被打成 <private>（例如
fcc_loadCaptureServiceNamed: error '<private>' trying to load dylib ...），看不到细节。
这个补丁往 iOS 16 的 launchd.plist 缓存（rootfs.launchd_cache 写的那个）里加一个一次性任务
com.apple.refract.logging：开机后跑 /usr/bin/log config，把 os_log 配置成
private_data:on 与 level:debug（logd 可能还没起，所以带重试）。默认不开，需要时加 --with logging。
"""
from core.jailbreak_mode import selected_mode
from core.patch import Patch
from patches.system.ios16.impl.rootfs import oscar
from patches.system.ios16.impl.rootfs.common import system
from patches.system.ios16.rootfs import launchd_cache

LABEL = "com.apple.refract.logging"
DAEMON = "/System/Library/LaunchDaemons/" + LABEL + ".plist"
COMMAND = ("for i in 1 2 3 4 5; do /usr/bin/log config --mode private_data:on && "
           "/usr/bin/log config --mode level:debug && break; sleep 5; done")


def job():
    return {
        "Label": LABEL,
        "Program": "/bin/sh",
        "ProgramArguments": ["/bin/sh", "-c", COMMAND],
        "UserName": "root",
        "RunAtLoad": True,
        "ThrottleInterval": 30,
        "StandardOutPath": "/dev/null",
        "StandardErrorPath": "/dev/null",
        "EnvironmentVariables": {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin"},
    }


def edit(cache):
    """launchd_cache.compose 的 edit 钩子：把日志任务放进 LaunchDaemons。"""
    jobs = cache.get("LaunchDaemons")
    if not isinstance(jobs, dict):
        raise ValueError("launchd.plist 里没有 LaunchDaemons dict")
    jobs[DAEMON] = job()


class Logging(Patch):
    id = "rootfs.logging"
    layer = "rootfs"
    role = "finalize"
    feature = "logging"
    requires = ("rootfs.base_stream",)
    after = ("rootfs.launchd_cache",)
    note = "开机把 os_log 开到 private_data:on + level:debug（--with logging）"

    def apply(self, ctx, art=None):
        features = ctx.t["features"]
        mode = selected_mode(ctx.t) if {"rootless", "rootful"} & set(features) else None
        launchd_cache.deploy(ctx.ssh, system(ctx), mode, oscar.job(oscar.pad(ctx)), edit=edit)
        ctx.patch_reports[self.id] = dict(job=LABEL, private_data=True, level="debug")
