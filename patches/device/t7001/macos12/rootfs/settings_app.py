"""Refract.app：在 iPad 上改本项目各代理的偏好（屏幕键盘、触摸、Home 键与电源键、旋转、睡眠、SSH），源码在 rootfs/refract_app。

- /System/Applications/Refract.app：原生 AppKit，关窗即退出，不常驻。界面文字在 strings/*.strings，键就是英文原文。
- /usr/libexec/refract-settingsd + LaunchDaemon com.refract.settings：替 App 改要 root 的几项（触摸插件的偏好、pmset 时长、
  登录窗口键盘样子、SSH 开放范围）。只收白名单里的键和取值，只应答占着控制台的管理员；SSH 另要当场输管理员密码。
  launchd 按需拉起，空闲 20 秒退出。
SSH 的选择写在 /usr/local/etc/refract/ssh-mode，由 sshd.sh 读（firstboot.SSHD_SH）。

端口配置开关（ctx.t）："settings_app"（默认 True）。关掉时这一层为空，安装时删掉旧的。
"""
import plistlib
import subprocess
from pathlib import Path

from core.context import REPO
from patches.system.macos12.rootfs import ios_binary, layer

SRC = Path(REPO) / "patches/device/t7001/macos12/rootfs/refract_app"
APP = "System/Applications/Refract.app"
DAEMON = "usr/libexec/refract-settingsd"
PLIST = "System/Library/LaunchDaemons/com.refract.settings.plist"
LABEL = "com.refract.settings"
APP_ID = "com.refract.app"
SETTING = "settings_app"


def enabled(ctx):
    return bool(ctx.t.get(SETTING, True))


def languages():
    return ["en", *sorted(p.stem for p in (SRC / "strings").glob("*.strings"))]


def info():
    return dict(CFBundleIdentifier=APP_ID, CFBundleName="Refract", CFBundleExecutable="Refract", CFBundleIconFile="refract",
                CFBundlePackageType="APPL", CFBundleShortVersionString="1.0", CFBundleVersion="1",
                LSMinimumSystemVersion="12.0", NSHighResolutionCapable=True, CFBundleDevelopmentRegion="en",
                CFBundleLocalizations=languages())


def compile_objc(sources, frameworks, output):
    layer.compile([SRC / s for s in sources], output, "-Os", "-fobjc-arc", "-Wall", "-Wno-deprecated-declarations", frameworks=frameworks)


def make_icon(work, output):
    """icon.m 画 1024 点的图，缩成 iconset 再合成 icns。"""
    subprocess.run(["clang", "-fobjc-arc", str(SRC / "icon.m"), "-framework", "Cocoa", "-o", str(work / "icon")], check=True)
    subprocess.run([str(work / "icon"), str(work / "icon.png")], check=True)
    iconset = work / "refract.iconset"
    iconset.mkdir()
    for size in (16, 32, 128, 256, 512):
        for scale, suffix in ((1, ""), (2, "@2x")):
            pixels = str(size * scale)
            subprocess.run(["sips", "-z", pixels, pixels, str(work / "icon.png"), "--out",
                            str(iconset / f"icon_{size}x{size}{suffix}.png")], check=True, capture_output=True)
    subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(output)], check=True)


@layer.overlay("macos-settings-app")
def build(ctx, root):
    if not enabled(ctx):
        return []
    contents, daemon = root / APP / "Contents", root / DAEMON
    resources = contents / "Resources"
    for d in (resources, (root / PLIST).parent):
        d.mkdir(parents=True)
    compile_objc(["main.m", "ui.m", "settings.m", "status.m"], ["Cocoa", "QuartzCore", "IOKit", "Metal", "Security"], contents / "MacOS/Refract")
    make_icon(root.parent, resources / "refract.icns")
    (contents / "Info.plist").write_bytes(plistlib.dumps(info()))
    for lang in languages():
        (resources / f"{lang}.lproj").mkdir()
        source = SRC / f"strings/{lang}.strings"        # 英文没有表：键本身就是文字
        (resources / f"{lang}.lproj/Localizable.strings").write_text(source.read_text() if source.exists() else "")
    app = ios_binary.sign(root / APP, identifier=APP_ID)
    compile_objc(["helper.m"], ["Foundation", "Security", "SystemConfiguration"], daemon)
    (root / PLIST).write_bytes(plistlib.dumps(dict(Label=LABEL, ProgramArguments=["/" + DAEMON],
                                                   MachServices={LABEL: True})))
    return [app, ios_binary.sign(daemon, identifier=LABEL)]


class SettingsApp(layer.Layer):
    id = "rootfs.settings_app"
    settings = {"settings_app": True}
    note = "Refract.app 与 refract-settingsd：在设备上改本项目各代理的偏好，按需运行，不常驻"

    build = staticmethod(build)

    def report(self, ctx):
        return dict(installed=enabled(ctx))

    def apply(self, ctx, art=None):
        root = build(ctx)[0]
        ctx.patch_reports[self.id] = self.report(ctx)
        ctx.installation.mount_system()
        ctx.ssh.sh(f"/bin/rm -rf /mnt6/{APP}")        # 旧版本多出来的文件会让整包签名对不上
        ctx.ssh.deploy_path(str(root), "/mnt6", uid=0, gid=0)
        if not enabled(ctx):     # 之前装过、这次关掉：删掉
            ctx.ssh.sh(f"/bin/rm -f /mnt6/{DAEMON} /mnt6/{PLIST}")
        ctx.ssh.sync()
