"""macOS 首次启动：模板与 SSH、LaunchDaemons 等先写进系统卷的 firmlink 目录，收尾时由 rootfs.macos_data 整体搬进 Data。
不写 .AppleSetupDone，开机走设置助理建用户。"""
import os
import plistlib
import subprocess

from core import target
from patches.system.macos12.impl.rootfs import akd_identity, hwvol, oobe_keyboard, touchid_enroll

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
# diskarbitrationd"），所以挂一次不够：refract-hwvol（hwvol.c）常驻，阻塞在 kqueue 的文件系统事件上，
# 卷被卸掉就重挂（原来每 3 秒 mount | grep 一次，空闲时也不停唤醒）。
def hardware_volume(index):
    """index：容器里 role=Hardware 的卷编号（不固定，由 finish 按 role 找出）。"""
    return plistlib.dumps({
        "Label": "com.refract.hardware-volume",
        "ProgramArguments": [hwvol.BINARY, f"/dev/disk1s{index}", "/System/Volumes/Hardware"],
        "RunAtLoad": True, "KeepAlive": True, "ThrottleInterval": 10,
    }).decode()


# 交换文件：vm_compressor=4（boot-args）打开带 swap 的压缩器，但 iOS 内核的 vm.swapfileprefix 默认是
# /private/var/vm/swapfile（落在 Data 卷上）；改到 VM 卷（卷组里 role=VM，kc.apfs_vm_role 已按 swap 卷标记）。
# 前缀只在内核建下一个交换文件时读，越早改越好；sysctl 不持久，每次开机都要设。
# - VM 卷要等开机挂载阶段挂上：先每 2 秒查一次，最多 2 分钟；还没挂上就以非零退出，launchd 按
#   KeepAlive SuccessfulExit=false 在 ThrottleInterval（60 秒）后重跑，直到设成功（成功后退出码 0，不再拉起）。
# - 清理上次开机残留的交换文件，逐个文件判断，正在用的绝不删：
#   * VM 卷上的 $P*：走到这里说明本次开机 vm.swapfileprefix 还不是 $P（sysctl 不持久，只有本脚本会设），
#     内核这次开机还没按这个前缀建过文件，所以这些都是上次开机留下的，逐个删（只删普通文件，不跟符号链接）。
#   * 内核默认前缀 /private/var/vm/swapfile*：本次开机内核可能已经在用。只有同时满足
#     ① vm.swapusage 的 total 为 0（内核此刻没有任何已分配的交换段）和
#     ② 文件的 ctime 早于 kern.boottime（内核建/复用交换文件时以 O_TRUNC 打开并预分配，ctime 必然落在本次开机之后）
#     才删；任一条件不满足就留着，下次开机再判断。拿不到 boottime 时不删。
# - 结果写统一日志（logger -t refract-swap）和 /private/var/log/refract-swap.log。
# 上机核对：sysctl vm.swapfileprefix（应为 /System/Volumes/VM/swapfile）、sysctl vm.swapusage、ls -l /System/Volumes/VM。
SWAP_PLIST = "/mnt6/Library/LaunchDaemons/com.refract.swapfile-prefix.plist"
SWAP_TARGET = "/System/Volumes/VM/swapfile"
SWAP_SCRIPT = f"""P={SWAP_TARGET}
say() {{ /usr/bin/logger -t refract-swap "$*"; echo "$(/bin/date '+%F %T') $*"; }}
cur=$(/usr/sbin/sysctl -n vm.swapfileprefix 2>/dev/null) || {{ say "内核没有 vm.swapfileprefix，不重试"; exit 0; }}
[ "$cur" = "$P" ] && exit 0
i=0
until /sbin/mount | /usr/bin/grep -q ' on /System/Volumes/VM '; do
  i=$((i+1))
  [ $i -ge 60 ] && {{ say "VM 卷 2 分钟内没挂上，稍后由 launchd 重试"; exit 1; }}
  /bin/sleep 2
done
for f in "$P"*; do
  [ -f "$f" ] && [ ! -L "$f" ] || continue
  /bin/rm -f "$f" && say "删除上次开机残留的 $f"
done
OLD=/private/var/vm/swapfile
boot=$(/usr/sbin/sysctl -n kern.boottime 2>/dev/null | /usr/bin/sed -n 's/^{{ *sec *= *\\([0-9][0-9]*\\).*/\\1/p')
idle=0
case "$(/usr/sbin/sysctl -n vm.swapusage 2>/dev/null)" in
  "total = 0.00M"*) idle=1 ;;
esac
for f in "$OLD"*; do
  [ -f "$f" ] && [ ! -L "$f" ] || continue
  c=$(/usr/bin/stat -f %c "$f" 2>/dev/null)
  if [ $idle = 1 ] && [ -n "$boot" ] && [ -n "$c" ] && [ "$c" -lt "$boot" ]; then
    /bin/rm -f "$f" && say "删除上次开机残留的 $f"
  else
    say "保留 $f（可能正在使用：swapusage 非 0、ctime 不早于开机时间或读不到时间）"
  fi
done
/usr/sbin/sysctl -w vm.swapfileprefix="$P" >/dev/null 2>&1
if [ "$(/usr/sbin/sysctl -n vm.swapfileprefix 2>/dev/null)" != "$P" ]; then
  say "设置 vm.swapfileprefix 失败（当前 $(/usr/sbin/sysctl -n vm.swapfileprefix 2>/dev/null)）"
  exit 1
fi
say "vm.swapfileprefix=$P；$(/usr/sbin/sysctl -n vm.swapusage)"
"""
SWAP_PREFIX = plistlib.dumps({
    "Label": "com.refract.swapfile-prefix",
    "ProgramArguments": ["/bin/sh", "-c", SWAP_SCRIPT],
    "RunAtLoad": True,
    "KeepAlive": {"SuccessfulExit": False},
    "ThrottleInterval": 60,
    "StandardOutPath": "/private/var/log/refract-swap.log",
    "StandardErrorPath": "/private/var/log/refract-swap.log",
}).decode()

# SSH：refract-sshd（userland.SSHD，带 rootless 权限）常驻监听 2222，经 usbmux 用 iproxy 连。
# 启动前先配 lo0：内核 usbmux 用 sock_connect 连本机端口，不依赖 configd 配好回环。
# 只认密钥（authorized_keys 是 state/<设备>/macos-ssh/id_ed25519.pub）；开关 ssh_usb_only 打开时系统卷上有
# SSH_USB_FLAG（rootfs.macos_ssh_access 写），只听回环（usbmux 只走回环，Wi-Fi 上不暴露 root 的 sshd）。
# 标记放系统卷：本脚本在 Data 上，切换开关不必重写 Data。StrictModes=yes：/var/root 与 .ssh 的属主/权限在 prepare 里设好。
# ::1 那条在 inet6 配不上时只是绑定失败、sshd 照常听 127.0.0.1。
SSH_ETC = "/usr/local/etc/refract"
SSH_USB_FLAG = "usr/libexec/refract-ssh-usb-only"
SSHD_SH = ("#!/bin/sh\n"
           "/sbin/ifconfig lo0 127.0.0.1 netmask 255.0.0.0 up\n"
           "/sbin/ifconfig lo0 inet6 ::1 prefixlen 128 2>/dev/null\n"
           f"[ -e /{SSH_USB_FLAG} ] && set -- -o ListenAddress=127.0.0.1 -o ListenAddress=::1\n"
           # 用户在设备上的选择（Refract.app → refract-settingsd 写 ssh-mode：all | usb | off，off 时另外 disable 本任务）
           f'[ "$(cat {SSH_ETC}/ssh-mode 2>/dev/null)" = usb ] && set -- -o ListenAddress=127.0.0.1 -o ListenAddress=::1\n'
           f"exec /usr/local/libexec/refract-sshd -D -e -p 2222 -h {SSH_ETC}/ssh_host_ed25519_key "
           "-o UsePAM=no -o PermitRootLogin=prohibit-password -o AuthorizedKeysFile=.ssh/authorized_keys "
           "-o PasswordAuthentication=no -o KbdInteractiveAuthentication=no "
           "-o StrictModes=yes \"$@\"\n")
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


# 可下载资源（桌面图片、字体、词典、语音、时区、证书补充……）的目录地址。mobileassetd 在 csr_check 报告 APPLE_INTERNAL 时把系统
# 当成 Apple 内部版本，去 basejumper.apple.com 取目录，外网解析不到，列表一直是空的；本项目的 csrctl 正好放开了这一位
# （kc/xnu/csr.c，看日志要用）。按类型写上公开地址即可，它优先于内部地址。
# 列表：mobileassetd（21G115）里出现的和常见的类型，逐个请求过 mesu.apple.com/assets/macos，2026-12-23 有应答的都在这里；
# 其余类型公开服务器返回 403（走别的接口或已停用）。KextDenyList 有应答但不取：移植进来的 kext 不需要再过一道黑名单。
MOBILEASSET_URL = "https://mesu.apple.com/assets/macos/"
MOBILEASSET_TYPES = """
CoreSuggestions DesktopPicture DictionaryServices.dictionaryOSX EmbeddedSpeech Font3 Font4 Font5 Font6
Font7 GeoPolygonDataAssets LinguisticData MacinTalkVoiceAssets MediaSupport PKITrustSupplementals
ProactiveEventTrackerAssets RawCamera.Camera SpeechTranslationAssets TTSAXResourceModelAssets
TimeZoneUpdate VoiceServices.CombinedVocalizerVoices VoiceServices.CustomVoice
VoiceServices.GryphonVoice VoiceServices.VoiceResources VoiceServicesVocalizerVoice
VoiceTriggerAssetsMac
""".split()
MOBILEASSET_PLIST = "/mnt6/Library/Preferences/com.apple.MobileAsset.plist"


def mobileasset_preferences():
    return plistlib.dumps({f"MobileAssetServerURL-com.apple.MobileAsset.{t}": MOBILEASSET_URL for t in MOBILEASSET_TYPES})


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
    keep = getattr(ctx, "keep_data", False)
    if keep:
        # --keep-data 沿用原机 Data：System 上可能已缝好 firmlink（/private、/Library、/usr/local…
        # 指向 Data），先挂上 Data，下面经 firmlink 的写入才有落点，不会 EPERM/ENOENT。
        ctx.installation.mount_data()
    session = ctx.ssh
    # macOS 的 /private、/Library、/Users 等经 firmlink 指向 Data 卷：全新安装先把模板铺到系统卷根
    # （不覆盖已有文件），收尾时 rootfs.macos_data 连同下面写的文件一起搬进 Data。必须在下面 mkdir
    # 之前，目录才拿到模板权限。
    # --keep-data 时 Data 已有内容，跳过模板铺入：旧 System 上已缝好的 firmlink 会让 cp 递归走进
    # Data 卷，在 j81 上遍历不完而 120s 超时；也避免模板覆盖用户数据。
    # ramdisk 写不了 SIP 属性（com.apple.rootless 扩展属性、restricted 目录上的 chmod），cp 会报错返回非零；
    # 这些按 rootless.conf 由开机任务 rootless-init 补上
    if not keep:
        session.sh("cp -Rpn /mnt6/System/Library/Templates/Data/. /mnt6/ 2>/dev/null; true", timeout=3600)
    else:
        # 跳过模板后 /mnt6/Library 等目录可能不存在；若旧的 firmlink 还在，目标目录不在 /mnt7 上
        # 缝 firmlink 查不到（vnode_lookupat ENOENT），所以两侧都把要写的目录建好。
        session.sh("umask 022; "
                   "mkdir -p /mnt7/Library/LaunchDaemons /mnt7/Library/Preferences "
                   "/mnt7/usr/local/etc/refract "
                   "/mnt6/Library/LaunchDaemons /mnt6/Library/Preferences "
                   "/mnt6/usr/local/etc/refract 2>/dev/null || true; "
                   "/usr/sbin/chown 0:0 /mnt7/Library/LaunchDaemons /mnt7/Library/Preferences "
                   "/mnt7/usr/local/etc/refract /mnt6/Library/LaunchDaemons /mnt6/Library/Preferences "
                   "/mnt6/usr/local/etc/refract 2>/dev/null || true; "
                   "chmod 755 /mnt7/Library/LaunchDaemons /mnt7/Library/Preferences "
                   "/mnt7/usr/local/etc/refract /mnt6/Library/LaunchDaemons /mnt6/Library/Preferences "
                   "/mnt6/usr/local/etc/refract 2>/dev/null || true")
    # ramdisk 的 umask 是 0：不显式设 umask，mkdir/cat 建出的是 0777 目录、0666 文件。下面凡是 root 会执行
    # 或信任的内容（launchd 的 disabled.plist、LaunchDaemons、sshd.sh、主机密钥）都显式 umask 022 并逐个设
    # 属主 root:wheel 与权限（目录 755、脚本 755、plist 644、私钥 600），已存在的目录也一并改回。
    session.sh("umask 022; mkdir -p /mnt6/private/var/db/com.apple.xpc.launchd /mnt6/private/var/root/.ssh "
               "/mnt6/System/Volumes/Data 2>/dev/null || true; "
               "/usr/sbin/chown 0:0 /mnt6/private/var/db/com.apple.xpc.launchd 2>/dev/null || true; "
               "chmod 755 /mnt6/private/var/db/com.apple.xpc.launchd 2>/dev/null || true")
    session.sh(f"umask 022; cat > {LAUNCHD_DISABLED} && "
               f"(/usr/sbin/chown 0:0 {LAUNCHD_DISABLED} 2>/dev/null || true) && "
               f"(chmod 644 {LAUNCHD_DISABLED} 2>/dev/null || true)", data=SSHD_ON.encode())
    session.sh(f"umask 022; mkdir -p {DAEMONS} 2>/dev/null || true; "
               f"(/usr/sbin/chown 0:0 {DAEMONS} 2>/dev/null || true); "
               f"(chmod 755 {DAEMONS} 2>/dev/null || true); "
               f"cat > {CONSOLE_PLIST} && "
               f"(/usr/sbin/chown 0:0 {CONSOLE_PLIST} 2>/dev/null || true) && "
               f"(chmod 644 {CONSOLE_PLIST} 2>/dev/null || true)",
               data=CONSOLE.encode())
    hwvol.install(ctx)                           # /usr/libexec/refract-hwvol（Hardware 卷掉了就重挂）
    session.sh(f"umask 022; cat > {HARDWARE_PLIST} && "
               f"(/usr/sbin/chown 0:0 {HARDWARE_PLIST} 2>/dev/null || true) && "
               f"(chmod 644 {HARDWARE_PLIST} 2>/dev/null || true)",
               data=hardware_volume(hardware).encode())
    session.sh(f"umask 022; cat > {SWAP_PLIST} && "
               f"(/usr/sbin/chown 0:0 {SWAP_PLIST} 2>/dev/null || true) && "
               f"(chmod 644 {SWAP_PLIST} 2>/dev/null || true)",
               data=SWAP_PREFIX.encode())
    # /Library/Preferences 全新安装由模板铺好，--keep-data 由上面建好
    session.sh(f"umask 022; cat > {MOBILEASSET_PLIST} && "
               f"(/usr/sbin/chown 0:0 {MOBILEASSET_PLIST} 2>/dev/null || true) && "
               f"(chmod 644 {MOBILEASSET_PLIST} 2>/dev/null || true)", data=mobileasset_preferences())
    session.deploy_path(ssh_key() + ".pub", "/mnt6/private/var/root/.ssh/authorized_keys")
    etc = "/mnt6" + SSH_ETC
    # /usr/local 是 firmlink，macos_data 收尾时连同权限搬进 Data：链上每一级都要是 root:wheel 755，
    # 否则任何用户都能改 root 运行的 sshd.sh、换掉主机密钥。
    chain = " ".join(("/mnt6/usr/local", "/mnt6/usr/local/etc", etc))
    session.sh(f"umask 022; mkdir -p {etc} 2>/dev/null || true; "
               f"(/usr/sbin/chown 0:0 {chain} 2>/dev/null || true); "
               f"(chmod 755 {chain} 2>/dev/null || true)")
    session.sh(f"umask 077; cat > {etc}/ssh_host_ed25519_key && "
               f"(/usr/sbin/chown 0:0 {etc}/ssh_host_ed25519_key 2>/dev/null || true) && "
               f"(chmod 600 {etc}/ssh_host_ed25519_key 2>/dev/null || true)", data=open(ssh_host_key(), "rb").read())
    session.sh(f"umask 022; cat > {etc}/sshd.sh && "
               f"(/usr/sbin/chown 0:0 {etc}/sshd.sh 2>/dev/null || true) && "
               f"(chmod 755 {etc}/sshd.sh 2>/dev/null || true)",
               data=SSHD_SH.encode())
    plist = f"{DAEMONS}/com.refract.sshd.plist"
    session.sh(f"umask 022; cat > {plist} && "
               f"(/usr/sbin/chown 0:0 {plist} 2>/dev/null || true) && "
               f"(chmod 644 {plist} 2>/dev/null || true)",
               data=SSHD_PLIST.encode())
    # StrictModes=yes：home 与 .ssh 必须属 root、组/其他不可写
    session.sh("/usr/sbin/chown 0:0 /mnt6/private/var/root 2>/dev/null || true; "
               "chmod go-w /mnt6/private/var/root 2>/dev/null || true; "
               "/usr/sbin/chown -R 0:0 /mnt6/private/var/root/.ssh 2>/dev/null || true; "
               "chmod 700 /mnt6/private/var/root/.ssh 2>/dev/null || true; "
               "chmod 600 /mnt6/private/var/root/.ssh/authorized_keys 2>/dev/null || true")
    oobe_keyboard.install(ctx)                   # 没有实体键盘：屏幕键盘（设置助理、登录窗口和正常桌面）
    touchid_enroll.install(ctx)                  # Touch ID 录入用的 bktok + 注入 dylib
    akd_identity.install(ctx)                    # akd 对 Apple ID 服务器报 J81AP 的 dylib + 配置


def init_data(ctx):
    ctx.installation.mount_data()
    ctx.ssh.sh(f"touch /mnt7/.refract-{ctx.t['version']}-data")
