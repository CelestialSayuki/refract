"""macOS 首次启动：模板与 SSH、LaunchDaemons 等先写进系统卷的 firmlink 目录，收尾时由 rootfs.macos_data 整体搬进 Data。
不写 .AppleSetupDone，开机走设置助理建用户。"""
import os
import subprocess

from core import target
from patches.system.macos12.impl.rootfs import akd_identity, oobe_keyboard, touchid_enroll

LAUNCHD_DISABLED = "/mnt6/private/var/db/com.apple.xpc.launchd/disabled.plist"
SSHD_ON = ('<?xml version="1.0" encoding="UTF-8"?>\n'
           '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
           '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
           '<plist version="1.0"><dict><key>com.openssh.sshd</key><false/></dict></plist>\n')

# 串口 root shell：serial=3 时控制台收发都走串口；没有 usbmux、网络未通时唯一的交互入口。
# 主机端读串口日志、用 tools/serial_send.py 发命令。没有控制终端（无作业控制），够查日志。
# /System/Library/LaunchDaemons 带 restricted 标志，ramdisk 写不进，放 /Library/LaunchDaemons
DAEMONS = "/mnt6/Library/LaunchDaemons"
CONSOLE_PLIST = f"{DAEMONS}/com.refract.console.plist"
CONSOLE = ('<?xml version="1.0" encoding="UTF-8"?>\n'
           '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
           '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
           '<plist version="1.0"><dict>'
           '<key>Label</key><string>com.refract.console</string>'
           '<key>ProgramArguments</key><array><string>/bin/sh</string><string>-c</string>'
           '<string>echo "[refract console] $$"; exec /bin/bash -i</string></array>'
           '<key>StandardInPath</key><string>/dev/console</string>'
           '<key>StandardOutPath</key><string>/dev/console</string>'
           '<key>StandardErrorPath</key><string>/dev/console</string>'
           '<key>EnvironmentVariables</key><dict><key>TERM</key><string>dumb</string>'
           '<key>HOME</key><string>/var/root</string>'
           '<key>PATH</key><string>/usr/bin:/bin:/usr/sbin:/sbin:/usr/libexec</string></dict>'
           '<key>RunAtLoad</key><true/><key>KeepAlive</key><true/>'
           '</dict></plist>\n')

# Hardware 卷（卷组里 role=Hardware，存 FactoryData；编号不固定）：真机由系统在开机时挂到 /System/Volumes/Hardware，
# 这里没人挂，该路径落在只读的根卷上。mobileactivationd 的 main 要在 /System/Volumes/Hardware/MobileActivation
# 下建目录和 data_ark.plist，遇到 EROFS 就 os_crash（"Failed to create required directories."），崩溃循环，
# akd 的 BAA 请求（signWithBAAHeaders）没人应，Apple ID 登录要等满 60 秒超时才出密码框。
HARDWARE_PLIST = "/mnt6/Library/LaunchDaemons/com.refract.hardware-volume.plist"
# diskarbitrationd 会在开机后把这个卷卸掉（串口 "unmounting volume Hardware, requested by: umount, parent:
# diskarbitrationd"），所以挂一次不够：常驻循环，掉了就重挂
def hardware_volume(index):
    """index：容器里 role=Hardware 的卷编号（不固定，由 finish 按 role 找出）。"""
    script = ("while :; do /sbin/mount | /usr/bin/grep -q ' on /System/Volumes/Hardware ' || "
              f"/sbin/mount_apfs -o noexec,nobrowse,noatime /dev/disk1s{index} /System/Volumes/Hardware 2>/dev/null; "
              "/bin/sleep 3; done")
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
            '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
            '<plist version="1.0"><dict>'
            '<key>Label</key><string>com.refract.hardware-volume</string>'
            '<key>ProgramArguments</key><array><string>/bin/sh</string><string>-c</string>'
            f'<string>{script.replace("&", "&amp;")}</string></array>'
            '<key>RunAtLoad</key><true/><key>KeepAlive</key><true/>'
            '</dict></plist>\n')


# 交换文件：vm_compressor=4（boot-args）打开带 swap 的压缩器，但 vm.swapfileprefix 默认是 iOS 的 /private/var/vm/swapfile，
# 这里不存在；改到 VM 卷（卷组里 role=VM，已按 swap 卷标记）。VM 卷没挂上就不改。
SWAP_PLIST = "/mnt6/Library/LaunchDaemons/com.refract.swapfile-prefix.plist"
SWAP_SCRIPT = ("i=0; while [ $i -lt 60 ] && ! /sbin/mount | /usr/bin/grep -q ' on /System/Volumes/VM '; do "
               "/bin/sleep 1; i=$((i+1)); done; /sbin/mount | /usr/bin/grep -q ' on /System/Volumes/VM ' && "
               "/usr/sbin/sysctl -w vm.swapfileprefix=/System/Volumes/VM/swapfile")
SWAP_PREFIX = ('<?xml version="1.0" encoding="UTF-8"?>\n'
               '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
               '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
               '<plist version="1.0"><dict>'
               '<key>Label</key><string>com.refract.swapfile-prefix</string>'
               '<key>ProgramArguments</key><array><string>/bin/sh</string><string>-c</string>'
               f'<string>{SWAP_SCRIPT.replace("&", "&amp;")}</string></array>'
               '<key>RunAtLoad</key><true/>'
               '</dict></plist>\n')

# SSH：refract-sshd（userland.SSHD，带 rootless 权限）常驻监听 2222，经 usbmux 用 iproxy 连。
# 启动前先配 lo0：内核 usbmux 用 sock_connect 连本机端口，不依赖 configd 配好回环。
# 只听回环（usbmux 只走回环；Wi-Fi 上不暴露 root 的 sshd），只认密钥（authorized_keys 是
# state/<设备>/macos-ssh/id_ed25519.pub），StrictModes=yes：/var/root 与 .ssh 的属主/权限在 prepare 里设好。
# ::1 那条在 inet6 配不上时只是绑定失败、sshd 照常听 127.0.0.1。
SSH_ETC = "/usr/local/etc/refract"
SSHD_SH = ("#!/bin/sh\n"
           "/sbin/ifconfig lo0 127.0.0.1 netmask 255.0.0.0 up\n"
           "/sbin/ifconfig lo0 inet6 ::1 prefixlen 128 2>/dev/null\n"
           f"exec /usr/local/libexec/refract-sshd -D -e -p 2222 -h {SSH_ETC}/ssh_host_ed25519_key "
           "-o ListenAddress=127.0.0.1 -o ListenAddress=::1 "
           "-o UsePAM=no -o PermitRootLogin=prohibit-password -o AuthorizedKeysFile=.ssh/authorized_keys "
           "-o PasswordAuthentication=no -o KbdInteractiveAuthentication=no "
           "-o StrictModes=yes\n")
SSHD_PLIST = ('<?xml version="1.0" encoding="UTF-8"?>\n'
              '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
              '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
              '<plist version="1.0"><dict>'
              '<key>Label</key><string>com.refract.sshd</string>'
              f'<key>ProgramArguments</key><array><string>/bin/sh</string><string>{SSH_ETC}/sshd.sh</string></array>'
              '<key>RunAtLoad</key><true/><key>KeepAlive</key><true/>'
              '<key>ThrottleInterval</key><integer>10</integer>'
              '<key>StandardErrorPath</key><string>/private/var/log/refract-sshd.log</string>'
              '</dict></plist>\n')


def ssh_key():
    """state/<设备>/macos-ssh/id_ed25519：登录 macOS root 用。"""
    directory = os.path.join(target.state_dir(), "macos-ssh")
    key = os.path.join(directory, "id_ed25519")
    if not os.path.exists(key):
        os.makedirs(directory, exist_ok=True)
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", key], check=True)
    return key


def ssh_host_key():
    """state/<设备>/macos-ssh/host_ed25519：refract-sshd 的主机密钥（重装不变，免得 known_hosts 报警）。"""
    key = os.path.join(target.state_dir(), "macos-ssh", "host_ed25519")
    if not os.path.exists(key):
        os.makedirs(os.path.dirname(key), exist_ok=True)
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", key], check=True)
    return key


def prepare(ctx, hardware):
    ctx.installation.mount_system()
    session = ctx.ssh
    # macOS 的 /private、/Library、/Users 等经 firmlink 指向 Data 卷：先把模板铺到系统卷根（不覆盖已有文件），
    # 收尾时 rootfs.macos_data 连同下面写的文件一起搬进 Data。必须在下面 mkdir 之前，目录才拿到模板权限。
    # ramdisk 写不了 SIP 属性（com.apple.rootless 扩展属性、restricted 目录上的 chmod），cp 会报错返回非零；
    # 这些按 rootless.conf 由开机任务 rootless-init 补上
    session.sh("cp -Rpn /mnt6/System/Library/Templates/Data/. /mnt6/ 2>/dev/null; true")
    # ramdisk 的 umask 是 0：不显式设 umask，mkdir/cat 建出的是 0777 目录、0666 文件。下面凡是 root 会执行
    # 或信任的内容（launchd 的 disabled.plist、LaunchDaemons、sshd.sh、主机密钥）都显式 umask 022 并逐个设
    # 属主 root:wheel 与权限（目录 755、脚本 755、plist 644、私钥 600），已存在的目录也一并改回。
    session.sh("umask 022; mkdir -p /mnt6/private/var/db/com.apple.xpc.launchd /mnt6/private/var/root/.ssh "
               "/mnt6/System/Volumes/Data && "
               "/usr/sbin/chown 0:0 /mnt6/private/var/db/com.apple.xpc.launchd && "
               "chmod 755 /mnt6/private/var/db/com.apple.xpc.launchd")
    session.sh(f"umask 022; cat > {LAUNCHD_DISABLED} && /usr/sbin/chown 0:0 {LAUNCHD_DISABLED} && "
               f"chmod 644 {LAUNCHD_DISABLED}", data=SSHD_ON.encode())
    session.sh(f"umask 022; mkdir -p {DAEMONS} && /usr/sbin/chown 0:0 {DAEMONS} && chmod 755 {DAEMONS} && "
               f"cat > {CONSOLE_PLIST} && /usr/sbin/chown 0:0 {CONSOLE_PLIST} && chmod 644 {CONSOLE_PLIST}",
               data=CONSOLE.encode())
    session.sh(f"cat > {HARDWARE_PLIST} && /usr/sbin/chown 0:0 {HARDWARE_PLIST} && chmod 644 {HARDWARE_PLIST}",
               data=hardware_volume(hardware).encode())
    session.sh(f"cat > {SWAP_PLIST} && /usr/sbin/chown 0:0 {SWAP_PLIST} && chmod 644 {SWAP_PLIST}",
               data=SWAP_PREFIX.encode())
    session.deploy_path(ssh_key() + ".pub", "/mnt6/private/var/root/.ssh/authorized_keys")
    etc = "/mnt6" + SSH_ETC
    # /usr/local 是 firmlink，macos_data 收尾时连同权限搬进 Data：链上每一级都要是 root:wheel 755，
    # 否则任何用户都能改 root 运行的 sshd.sh、换掉主机密钥。
    chain = " ".join(("/mnt6/usr/local", "/mnt6/usr/local/etc", etc))
    session.sh(f"umask 022; mkdir -p {etc} && /usr/sbin/chown 0:0 {chain} && chmod 755 {chain}")
    session.sh(f"umask 077; cat > {etc}/ssh_host_ed25519_key && /usr/sbin/chown 0:0 {etc}/ssh_host_ed25519_key && "
               f"chmod 600 {etc}/ssh_host_ed25519_key", data=open(ssh_host_key(), "rb").read())
    session.sh(f"umask 022; cat > {etc}/sshd.sh && /usr/sbin/chown 0:0 {etc}/sshd.sh && chmod 755 {etc}/sshd.sh",
               data=SSHD_SH.encode())
    plist = f"{DAEMONS}/com.refract.sshd.plist"
    session.sh(f"umask 022; cat > {plist} && /usr/sbin/chown 0:0 {plist} && chmod 644 {plist}",
               data=SSHD_PLIST.encode())
    # StrictModes=yes：home 与 .ssh 必须属 root、组/其他不可写
    session.sh("/usr/sbin/chown 0:0 /mnt6/private/var/root && chmod go-w /mnt6/private/var/root && "
               "/usr/sbin/chown -R 0:0 /mnt6/private/var/root/.ssh && chmod 700 /mnt6/private/var/root/.ssh && "
               "chmod 600 /mnt6/private/var/root/.ssh/authorized_keys")
    oobe_keyboard.install(ctx)                   # 没有实体键盘：屏幕键盘（设置助理、登录窗口和正常桌面）
    touchid_enroll.install(ctx)                  # Touch ID 录入用的 bktok + 注入 dylib
    akd_identity.install(ctx)                    # akd 对 Apple ID 服务器报 J81AP 的 dylib + 配置


def init_data(ctx):
    ctx.installation.mount_data()
    ctx.ssh.sh(f"touch /mnt7/.refract-{ctx.t['version']}-data")
