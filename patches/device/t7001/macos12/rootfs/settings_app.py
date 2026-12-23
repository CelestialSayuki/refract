"""Refract.app：平板/电脑两种用法与键盘、触摸、按键、旋转、睡眠、SSH 的设置，见 impl/rootfs/settings_app.py。"""
from core.patch import Patch


class SettingsApp(Patch):
    id = "rootfs.settings_app"
    layer = "rootfs"
    role = "overlay"
    feature = "macos"
    requires = ("rootfs.macos_userland",)
    settings = {"settings_app": True}                 # 同 impl/rootfs/settings_app.py SETTING 与 enabled()
    note = "Refract.app 与 refract-settingsd：在设备上改本项目各代理的偏好，按需运行，不常驻"

    def replaces(self, ctx):
        from core.patch import files_under
        from patches.device.t7001.macos12.impl.rootfs.settings_app import build
        return files_under(build(ctx)[0])

    def apply(self, ctx, art=None):
        from patches.device.t7001.macos12.impl.rootfs.settings_app import APP, DAEMON, PLIST, build, enabled
        root, _ = build(ctx)
        install = enabled(ctx)
        ctx.patch_reports[self.id] = dict(installed=install)
        ctx.installation.mount_system()
        ctx.ssh.sh(f"/bin/rm -rf /mnt6/{APP}")        # 旧版本多出来的文件会让整包签名对不上
        ctx.ssh.deploy_path(str(root), "/mnt6", uid=0, gid=0)
        if not install:     # 之前装过、这次关掉：删掉
            ctx.ssh.sh(f"/bin/rm -f /mnt6/{DAEMON} /mnt6/{PLIST}")
        ctx.ssh.sync()
