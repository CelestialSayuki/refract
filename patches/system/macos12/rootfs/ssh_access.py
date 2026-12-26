"""macOS 的 SSH 登录方式（开关 ssh_usb_only）：在系统卷放/删标记，sshd.sh 启动时看它决定只听回环还是所有网卡。"""
from core.patch import Patch
from patches.lib.jailbreak import ssh_access


class MacosSshAccess(Patch):
    id = "rootfs.macos_ssh_access"
    layer = "rootfs"
    role = "overlay"
    feature = "macos"
    requires = ("rootfs.macos_userland",)
    after = ("rootfs.macos_userland",)
    settings = ssh_access.SETTINGS
    note = "ssh_usb_only=True 时 SSH 只能经 USB；默认 Wi-Fi 也能连。两种都只认密钥"

    def apply(self, ctx, art=None):
        from patches.system.macos12.impl.rootfs.firstboot import SSH_USB_FLAG
        ctx.installation.mount_system()
        flag = f"/mnt6/{SSH_USB_FLAG}"
        ctx.ssh.sh(f"umask 022; : > {flag} && /usr/sbin/chown 0:0 {flag}" if ssh_access.usb_only(ctx) else f"/bin/rm -f {flag}")
        ctx.ssh.sync()
