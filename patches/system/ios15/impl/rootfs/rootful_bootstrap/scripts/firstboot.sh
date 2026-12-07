#!/bin/sh
set -eu
PATH=/usr/bin:/bin:/usr/sbin:/sbin
export PATH HOME=/var/root TMPDIR=/var/tmp
umask 077
BASE=/.refract-bootstrap/rootful
STATE=/var/lib/refract-rootful
/usr/libexec/refract-rootful-runtime verify --binding "$BASE/binding.json" --package "$BASE/package.identity"
IFS= read -r PACKAGE_ID < "$BASE/package.identity"
mkdir -p "$STATE"
/bin/sh -e "$BASE/setup-ssh.sh"
if [ -f "$STATE/configured" ]; then
    IFS= read -r INSTALLED_ID < "$STATE/configured"
    [ "$INSTALLED_ID" = "$PACKAGE_ID" ] || { echo 'foreign rootful package identity'; exit 78; }
else
    mkdir "$STATE/firstboot.lock" || { echo 'interrupted rootful firstboot; inspect transaction'; exit 78; }
    # Native firmware helper and genuine package postinst, not fabricated dpkg status.
    export NO_PASSWORD_PROMPT=1
    /bin/sh -e "$BASE/prep_bootstrap.sh"
    /usr/bin/dpkg -i "$BASE"/offline-debs/*.deb
    /usr/bin/dpkg --configure -a
    /usr/bin/dpkg --audit > "$STATE/dpkg-audit"
    [ ! -s "$STATE/dpkg-audit" ] || { echo 'dpkg audit incomplete'; exit 78; }
    /usr/bin/apt-get check
    printf '%s\n' "$PACKAGE_ID" > "$STATE/configured"
    : > /.procursus_strapped
    rmdir "$STATE/firstboot.lock"
fi
/usr/libexec/refract-rootful-runtime start --binding "$BASE/binding.json" --package "$BASE/package.identity"
if [ ! -f "$STATE/sileo-icon-registered" ]; then
    count=0
    while [ "$count" -lt 3 ]; do
        if /usr/bin/uicache -p /Applications/Sileo.app; then
            : > "$STATE/sileo-icon-registered"
            break
        fi
        count=$((count + 1))
        sleep 2
    done
fi
# 越狱开机：跑 rc.d、加载越狱 LaunchDaemons（palera1n 由 launchd hook 在开机早期做，这里由开机脚本补做）；
# refract.py boot --safe-mode（boot-args 带 refract_safe=1）时都跳过，sshd 照常（palera1n 安全模式也保留 sshd）
case " $(sysctl -n kern.bootargs 2>/dev/null) " in
*" refract_safe=1 "*)
    echo 'refract rootful: safe mode, skipping rc.d and LaunchDaemons' ;;
*)
    for script in /etc/rc.d/*; do
        if [ -x "$script" ]; then "$script" || echo "refract rootful: $script failed"; fi
    done
    /usr/libexec/refract-binpack/bin/launchctl bootstrap system /Library/LaunchDaemons || true ;;
esac

echo 'refract rootful: writable System15, real dpkg/apt configured, Sileo at /Applications/Sileo.app'
