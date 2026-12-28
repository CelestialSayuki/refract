"""ssh_usb_only 打开时 rootless 用的 OpenSSH 任务（15～17 同一套）。

- 自己的 sshd 只听 127.0.0.1:44、只认密钥；上游 com.openssh.sshd（22、所有网卡、可密码）由开机脚本停用。
- 守护任务：openssh-server 升级时 postinst 会 `launchctl load -w` 上游任务（-w 还清掉 disable），22 端口要到下次开机才关。
  上游 plist 或 dpkg 状态文件一变就把它重新 disable + bootout；触发时 postinst 可能还没跑，所以先处理一次再每 5 秒复查，共 2 分钟。
  不用 dpkg 的 post-invoke 钩子：不改包管理器行为，钩子出错也不会让 dpkg 失败。
"""
STOCK_LABEL = "com.openssh.sshd"
STOCK_PLIST = f"/var/jb/Library/LaunchDaemons/{STOCK_LABEL}.plist"
LISTEN = "127.0.0.1:44"
PLIST = "/var/jb/.refract/sshd.plist"
GUARD_PLIST = "/var/jb/.refract/sshd-guard.plist"
GUARD_SCRIPT = "/var/jb/.refract/sshd-guard.sh"
PATH = "/var/jb/usr/bin:/var/jb/bin:/var/jb/usr/sbin:/var/jb/sbin:/usr/bin:/bin:/usr/sbin:/sbin"

# 开机脚本里的一段：root 不留已知口令。写入 13 位随机 crypt 字符，不对应任何密码；已经写过就跳过，装过 alpine（/smx7MYTQIi2M）的换掉。
# 不用 pw(8)：它不接受 bootstrap 自带的 nobody（uid -2）
RANDOM_PASSWORD = """\
    if [ ! -f /var/jb/.refract/ssh-account-hardened ] || /var/jb/usr/bin/grep -q '^root:/smx7MYTQIi2M:' /var/jb/etc/master.passwd; then
        pwhash=$(LC_ALL=C /var/jb/usr/bin/tr -dc 'A-Za-z0-9./' < /dev/urandom | /var/jb/usr/bin/head -c 13)
        [ "${#pwhash}" -eq 13 ] || pwhash='*'
        /var/jb/usr/bin/sed -i "s|^root:[^:]*:|root:$pwhash:|" /var/jb/etc/master.passwd
        unset pwhash
        /var/jb/usr/sbin/pwd_mkdb -p /var/jb/etc/master.passwd
        : > /var/jb/.refract/ssh-account-hardened
    fi
"""


def daemon(label):
    # 命令行 -o 优先于 sshd_config（sshd 取第一个得到的值）
    return {
        "Label": label,
        "ProgramArguments": ["/var/jb/usr/sbin/sshd", "-D", "-e",
                             "-o", f"ListenAddress={LISTEN}",
                             "-o", "PasswordAuthentication=no",
                             "-o", "KbdInteractiveAuthentication=no",
                             "-o", "PermitRootLogin=prohibit-password",
                             "-o", "AuthenticationMethods=publickey",
                             "-o", "StrictModes=yes"],
        "UserName": "root", "RunAtLoad": True, "KeepAlive": True, "ThrottleInterval": 10,
        "StandardOutPath": "/var/jb/var/log/refract-sshd.log",
        "StandardErrorPath": "/var/jb/var/log/refract-sshd.log",
        "EnvironmentVariables": {"PATH": PATH},
    }


def guard(label):
    return {
        "Label": label,
        "ProgramArguments": ["/var/jb/bin/sh", GUARD_SCRIPT],
        "UserName": "root", "RunAtLoad": False,
        "WatchPaths": [STOCK_PLIST, "/var/jb/Library/dpkg/status"],
        "StandardOutPath": "/var/jb/var/log/refract-sshd-guard.log",
        "StandardErrorPath": "/var/jb/var/log/refract-sshd-guard.log",
    }


def guard_script(launchctl):
    return f"""#!/var/jb/bin/sh
# refract：包安装/升级后把上游 com.openssh.sshd（22 端口、所有网卡、可密码）重新停用
PATH={PATH}
export PATH
LAUNCHCTL={launchctl}
"$LAUNCHCTL" disable system/{STOCK_LABEL} 2>/dev/null || true
i=0
while [ "$i" -lt 24 ]; do
    if "$LAUNCHCTL" print system/{STOCK_LABEL} >/dev/null 2>&1; then
        "$LAUNCHCTL" disable system/{STOCK_LABEL} 2>/dev/null || true
        "$LAUNCHCTL" bootout system/{STOCK_LABEL} 2>/dev/null || true
        echo "$(date '+%F %T') refract: 上游 sshd 被包安装重新加载，已再次停用"
    fi
    i=$((i + 1))
    sleep 5
done
exit 0
"""
