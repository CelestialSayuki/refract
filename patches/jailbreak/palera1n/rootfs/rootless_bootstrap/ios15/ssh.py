"""Rootless OpenSSH setup：两种登录方式见下。"""
import base64
from pathlib import Path
import plistlib

from patches.jailbreak.common import ssh_access
from patches.jailbreak.palera1n.rootfs.rootless_bootstrap.openssh import (
    GUARD_PLIST, GUARD_SCRIPT, LISTEN, PLIST, STOCK_LABEL, STOCK_PLIST, daemon, guard, guard_script)
from patches.jailbreak.palera1n.upstream import artifacts as a

# 两种登录方式，由开关 ssh_usb_only 决定（patches/jailbreak/common/ssh_access.py）；包里两套都带，开机时 setup-ssh.sh 按
# 系统卷上的 MODE_FILE 选一种：
# - wifi（默认）：上游 com.openssh.sshd，22 端口听所有网卡，密钥或 root/alpine；
# - usb：refract 自己的 sshd 任务只听 127.0.0.1:44、只认密钥，root 口令随机且不保存，上游任务停用。
#   主机：`iproxy 2244 44`，再 `ssh -i <client key> -p 2244 root@127.0.0.1`。
# 客户端私钥在主机上生成（<prepare out>/ssh/client/id_ed25519，见 material()）或由调用方给公钥。
MODE_FILE = '/.refract-bootstrap/rootless/ssh-mode'
LABEL = 'com.refract.ios15.sshd'
GUARD_LABEL = 'com.refract.ios15.sshd-guard'
LAUNCHCTL = '/var/jb/usr/libexec/refract-binpack/bin/launchctl'
SETUP = '''#!/var/jb/bin/sh
PATH=/var/jb/usr/bin:/var/jb/bin:/var/jb/usr/sbin:/var/jb/sbin:/usr/bin:/bin:/usr/sbin:/sbin
export PATH
LAUNCHCTL=''' + LAUNCHCTL + '''
mkdir -p /var/jb/var/empty /var/jb/var/run /var/jb/var/log
chmod 0755 /var/jb/var/empty
# OpenSSH 9.7 always uses privilege separation with the compiled-in user "sshd";
# the bootstrap only ships "_sshd", so sshd aborts each connection after KEX until
# a real "sshd" user exists. Create it once (uid 574, group of _sshd).
if ! /var/jb/usr/bin/grep -q '^sshd:' /var/jb/etc/master.passwd; then
    printf 'sshd:*:574:75::0:0:sshd Privilege separation:/var/jb/var/empty:/var/jb/usr/bin/false\\n' >> /var/jb/etc/master.passwd
    /var/jb/usr/sbin/pwd_mkdb -p /var/jb/etc/master.passwd
fi
# Install the dedicated client public key for root key-based login.
mkdir -p /var/jb/var/root/.ssh
cat /var/jb/etc/ssh/refract-authorized_keys/root > /var/jb/var/root/.ssh/authorized_keys
chmod 700 /var/jb/var/root /var/jb/var/root/.ssh
chmod 600 /var/jb/var/root/.ssh/authorized_keys
# 登录方式（开关 ssh_usb_only）：部署时写在系统卷的 ssh-mode 里，不打进 Data 上的包，切换不会重装越狱环境
IFS= read -r MODE < ''' + MODE_FILE + ''' || MODE=wifi
if [ "$MODE" = usb ]; then
    # Never leave a known root password. pw(8) rejects the bootstrap's own `nobody` entry
    # (uid -2), so write a random 13-char crypt string directly (matches no password).
    if [ ! -f /var/jb/.refract/ssh-account-hardened ] || /var/jb/usr/bin/grep -q '^root:/smx7MYTQIi2M:' /var/jb/etc/master.passwd; then
        pwhash=$(LC_ALL=C /var/jb/usr/bin/tr -dc 'A-Za-z0-9./' < /dev/urandom | /var/jb/usr/bin/head -c 13)
        [ "${#pwhash}" -eq 13 ] || pwhash='*'
        /var/jb/usr/bin/sed -i "s|^root:[^:]*:|root:$pwhash:|" /var/jb/etc/master.passwd
        unset pwhash
        /var/jb/usr/sbin/pwd_mkdb -p /var/jb/etc/master.passwd
        : > /var/jb/.refract/ssh-account-hardened
    fi
    # Host keys (what sshd-keygen-wrapper would do for the stock inetd job).
    /var/jb/usr/bin/ssh-keygen -A
    # The stock job listens on every interface; keep it off (also undone by an
    # openssh-server upgrade's `launchctl load -w`, hence re-applied every boot).
    "$LAUNCHCTL" disable system/''' + STOCK_LABEL + ''' 2>/dev/null || true
    "$LAUNCHCTL" bootout system/''' + STOCK_LABEL + ''' 2>/dev/null || true
    if ! "$LAUNCHCTL" print system/''' + LABEL + ''' >/dev/null 2>&1; then
        "$LAUNCHCTL" bootstrap system ''' + PLIST + '''
    fi
    # Package upgrades re-enable the stock job mid-session; the guard re-disables it.
    if ! "$LAUNCHCTL" print system/''' + GUARD_LABEL + ''' >/dev/null 2>&1; then
        "$LAUNCHCTL" bootstrap system ''' + GUARD_PLIST + ''' 2>/dev/null || true
    fi
else
    # Upstream root is locked; give it the usual jailbreak password so Wi-Fi password login works.
    # Done once, and again after switching back from usb mode; a password the user set later is kept.
    if [ ! -f /var/jb/.refract/ssh-account-configured ] || [ -f /var/jb/.refract/ssh-account-hardened ]; then
        /var/jb/usr/bin/sed -i 's|^root:[^:]*:|root:/smx7MYTQIi2M:|' /var/jb/etc/master.passwd
        /var/jb/usr/sbin/pwd_mkdb -p /var/jb/etc/master.passwd
        : > /var/jb/.refract/ssh-account-configured
        rm -f /var/jb/.refract/ssh-account-hardened
    fi
    # Stock OpenSSH daemon: port 22 on all interfaces. `enable` undoes the disable left by usb mode.
    "$LAUNCHCTL" enable system/''' + STOCK_LABEL + ''' 2>/dev/null || true
    if ! "$LAUNCHCTL" print system/''' + STOCK_LABEL + ''' >/dev/null 2>&1; then
        "$LAUNCHCTL" bootstrap system ''' + STOCK_PLIST + '''
    fi
fi
'''


def material(out, public_key=None):
    if public_key is None:
        private, public_key = ssh_access.client_key(out / 'ssh/client', 'ed25519', 'refract-ios15-rootless-client')
        source = 'dedicated generated local key; private key stays outside payload/TC'
    else:
        public_key = Path(public_key)
        private = None
        source = 'caller-provided public key'
    text = public_key.read_text().strip()
    pieces = text.split()
    if len(pieces) < 2 or pieces[0] not in ('ssh-ed25519', 'ssh-rsa', 'ecdsa-sha2-nistp256') or '\n' in text:
        raise ValueError('SSH authorized key must be one ordinary public key, not a private key/options script')
    base64.b64decode(pieces[1], validate=True)
    # refract 自己的回环 sshd 与守护任务两种方式都带着，只有 usb 方式加载
    files = {
        'etc/ssh/refract-authorized_keys/root': ((text + '\n').encode(), 0o600),
        '.refract/setup-ssh.sh': (SETUP.encode(), 0o755),
        PLIST[len('/var/jb/'):]: (plistlib.dumps(daemon(LABEL), fmt=plistlib.FMT_XML), 0o644),
        GUARD_SCRIPT[len('/var/jb/'):]: (guard_script(LAUNCHCTL).encode(), 0o755),
        GUARD_PLIST[len('/var/jb/'):]: (plistlib.dumps(guard(GUARD_LABEL), fmt=plistlib.FMT_XML), 0o644),
    }
    report = dict(schema=3, configured=True, started_on_device=False, mode_file=MODE_FILE, user='root',
                  modes=dict(wifi=dict(listen='0.0.0.0:22', authentication='publickey+password', root_password='alpine'),
                             usb=dict(listen=LISTEN, authentication='publickey-only', root_password='random, discarded')),
                  public_key_source=source, public_key_sha256=a.sha(public_key),
                  private_client_key=str(private) if private else None,
                  host_keys_generated_on_firstboot=True, stock_daemon=STOCK_LABEL, launchd_label=LABEL, daemon=daemon(LABEL),
                  stock_daemon_guard=guard(GUARD_LABEL),
                  usb_usage='iproxy 2244 44; ssh -i <private_client_key> -p 2244 root@127.0.0.1',
                  package_files=list(files), separate_firstboot_approval=False)
    a.write_json(out / 'ssh-plan.json', report)
    return files, report
