"""iPad 上让越狱应用的图标显示出来。

iPad 的 SpringBoard 默认藏起非出厂的系统应用（MobileGestalt 的 hide-non-default-apps，iPhone 上是假），
Sileo 装好、uicache 也成功了，桌面上仍然没有。开机任务打开 SBShowNonDefaultSystemApps；已经开着就直接退出。13、14 由 checkra1n 的开机脚本做。
"""
from pathlib import Path

from core.context import REPO
from core.iosbuild import build_macho
from core.overlay import SourceItem, SourceOverlay
from patches.lib.userland import macho_patch

SOURCE = "patches/jailbreak/checkra1n/rootfs/refract-show-apps.c"
DEVICE_PATH = "/usr/libexec/refract-show-apps"
LABEL = "com.refract.show-apps"


def needed(ctx):
    return ctx.t["device"]["product"].startswith("iPad")


class ShowApps(SourceOverlay):
    id = "rootfs.show_apps"
    versions = ("ios15", "ios16", "ios17")
    feature = "palera1n"
    role = "finalize"
    note = "iPad 桌面显示越狱应用的图标"
    items = (SourceItem(source="patch:helper", dest=DEVICE_PATH, op="copy", depends_on_signing=True, mode=0o755, uid=0, gid=0),)

    def items_for(self, ctx):
        return self.items if needed(ctx) else ()

    def patch(self, ctx, name, item):
        output = Path(ctx.wk("show_apps")) / Path(DEVICE_PATH).name
        output.parent.mkdir(parents=True, exist_ok=True)
        build_macho(Path(REPO) / SOURCE, output, min_version=ctx.t["version"][3:] + ".0", optimize="-Os")
        macho_patch.sign(output, *macho_patch.SHA1_SHA256, *macho_patch.PAGE_4K)
        return str(output)

    def launchd_edit(self, ctx, cache):
        if needed(ctx):
            cache["LaunchDaemons"][f"/System/Library/LaunchDaemons/{LABEL}.plist"] = {
                "Label": LABEL, "ProgramArguments": [DEVICE_PATH], "UserName": "root", "RunAtLoad": True,
                "KeepAlive": {"SuccessfulExit": False}, "ThrottleInterval": 15,          # 有锁屏密码时，解锁前写不进去，隔 15 秒再试
                "StandardOutPath": "/dev/console", "StandardErrorPath": "/dev/console"}
