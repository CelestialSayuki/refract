#!/bin/sh
# 打开 diskarbitrationd（废纸篓、DMG、剩余空间要用），同时保证它绝不挂载本容器里别的系统（原机 iOS 等）的卷。
# 两道锁：关掉自动挂载，并把其余每个卷按 UUID 写进 fstab（ro,noauto）。少一道就不开；开了以后再盯 40 秒，真挂上了就关掉服务并卸载。
P=/Library/Preferences/SystemConfiguration/com.apple.DiskArbitration.diskarbitrationd.plist
S=com.apple.diskarbitrationd; T=/etc/fstab
root=$(mount | sed -n 's/^\([^ ]*\) on \/ (.*/\1/p')
case "$root" in /dev/disk*s*s*) ;; *) echo "认不出根卷 $root，不开"; exit 1;; esac
container=${root%s*}
others() { ls -d "$container"s* | grep -E "^${container}s[0-9]+$" | grep -vx "$root"; }
foreign() { mount | awk -v c="${container}s" -v r="$root" 'index($1, c) == 1 && $1 != r { print $1 }'; }

if [ ! -e $P ]; then
  /usr/libexec/PlistBuddy -c 'Add :DAAutoMountDisable bool true' $P >/dev/null; chown root:wheel $P; chmod 644 $P
fi
[ "$(/usr/libexec/PlistBuddy -c 'Print :DAAutoMountDisable' $P)" = true ] || { echo "自动挂载没关掉，不开"; exit 1; }
for v in $(others); do
  u=$(/System/Library/Filesystems/apfs.fs/Contents/Resources/apfs.util -k "${v#/dev/}" 2>&1)
  echo "$u" | grep -qE '^[0-9A-F]{8}(-[0-9A-F]{4}){3}-[0-9A-F]{12}$' || { echo "$v 读不到 UUID，不开"; exit 1; }
  grep -q "^UUID=$u none apfs ro,noauto" $T 2>/dev/null || echo "UUID=$u none apfs ro,noauto" >> $T
  grep -q "^UUID=$u none apfs ro,noauto" $T || { echo "$v 没写进 fstab，不开"; exit 1; }
done
sync
[ -z "$(foreign)" ] || { echo "别的系统的卷已经挂着，不开：$(foreign)"; exit 1; }
launchctl bootstrap system /System/Library/LaunchDaemons/$S.plist
end=$((SECONDS+40))
while [ $SECONDS -lt $end ]; do
  if [ -n "$(foreign)" ]; then
    echo "别的系统的卷被挂上了，关掉服务并卸载：$(foreign)"
    launchctl bootout system/$S; for v in $(foreign); do umount "$v"; done; exit 2
  fi
  sleep 0.1
done
echo "磁盘服务已开，没有挂载别的卷"
