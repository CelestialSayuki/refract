"""设备端调试日志：给指定 os_log 子系统装 Logging 配置（private data + debug）。默认关闭。

syslog 里的 <private> 参数只有装了 Logging 配置文件才会展开。iOS 自带
System/Library/Preferences/Logging/Subsystems/*.plist，例如 com.apple.sportsd.plist 里的
  DEFAULT-OPTIONS = { Level = { Enable = Debug; Persist = Debug; }; Privacy-Enable-Level = Private; }
这里给需要排查的子系统写同样内容的 plist。

用法: refract.py slots set <id> --setting verbose_logging=true 然后 patch-rootfs。
关掉(verbose_logging=false 或删掉设置)后再跑 patch-rootfs 会恢复原文件：首次覆盖前把原来的
文件拷到 <dest>.before-refract，原本不存在的则直接删掉。
"""
import plistlib

from core.patch import Patch
from patches.system.ios16.impl.rootfs.common import put, source, system

SETTING = "verbose_logging"
SETTINGS = {SETTING: False}
DIR = "System/Library/Preferences/Logging/Subsystems"
SUBSYSTEMS = ("com.apple.coremedia", "com.apple.CommCenter")
PROFILE = {
    "DEFAULT-OPTIONS": {
        "Level": {"Enable": "Debug", "Persist": "Debug"},
        "Privacy-Enable-Level": "Private",
    }
}


def enabled(ctx):
    return bool(ctx.t.get(SETTING, False))


def build(out):
    work = out / "verbose_logging"
    work.mkdir(parents=True, exist_ok=True)
    path = work / "profile.plist"
    path.write_bytes(plistlib.dumps(PROFILE, fmt=plistlib.FMT_XML))
    return path


class VerboseLogging(Patch):
    id = "rootfs.verbose_logging"
    layer = "rootfs"
    role = "overlay"
    feature = "core"
    requires = ("rootfs.base_stream",)
    settings = SETTINGS
    note = "调试日志：verbose_logging=True 时给 os_log 子系统装 private_data + debug 配置，关掉恢复原样"

    def apply(self, ctx, art=None):
        profile = build(source(ctx).out)
        rd, mnt = ctx.ssh, system(ctx)
        on, changed = enabled(ctx), []
        for name in SUBSYSTEMS:
            dest = f"{mnt}/{DIR}/{name}.plist"
            backup = dest + ".before-refract"
            if on:
                rd.sh(f'if [ -e "{dest}" ] && [ ! -e "{backup}" ]; then cp -p "{dest}" "{backup}"; fi')
                put(rd, profile, dest, 0o644)
                changed.append(name)
            else:
                rd.sh(f'if [ -e "{backup}" ]; then cp -p "{backup}" "{dest}" && rm -f "{backup}"; else rm -f "{dest}"; fi')
        rd.sh("sync")
        ctx.patch_reports[self.id] = dict(enabled=on, subsystems=changed)
