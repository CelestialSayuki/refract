"""设备端 SSH 的登录方式开关 `ssh_usb_only`（slots set --setting ssh_usb_only=true，或网页「系统设置」）。

关（默认）：各系统原来的方式。iOS 15 rootless / 16 开 22 端口，Wi-Fi 可连，密钥或 root/alpine 登录；
           13 / 14 的 dropbear 听 127.0.0.1:44，密钥或系统口令；macOS 的 2222 端口听所有网卡，只认密钥。
开：只听设备回环，要插 USB 经 iproxy 连，只认密钥，root 不留已知口令。
两种方式都会装主机生成的公钥。改了以后重跑 patch-rootfs 再 build 生效，来回切换不影响已装的越狱环境和用户数据。
"""
SETTING = "ssh_usb_only"
SETTINGS = {SETTING: False}


def usb_only(ctx):
    return bool(ctx.t.get(SETTING, False))
