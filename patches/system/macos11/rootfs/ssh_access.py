"""SSH 登录方式（开关 ssh_usb_only），同 macOS 12。"""
from patches.system.macos12.rootfs import ssh_access


class SshAccess(ssh_access.SshAccess):
    id = "rootfs.ssh_access"
