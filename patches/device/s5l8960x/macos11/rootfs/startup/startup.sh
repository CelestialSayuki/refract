#!/bin/sh
# 每次开机由 com.refract.startup 以 root 运行：按次序打开 launchd 没有自动载入的系统服务（rootfs.finish 只留了最基本的几个）。
# 次序和停顿都是上机一个个试出来的。keybagd 故意不开：它管的安全芯片密钥和原机 iOS 共用。
# 保险：开始时建 stopped，登录窗口稳定后才删。它若已经在，说明上次开机半路断了：这次什么都不开（SSH 照常），先看 startup.log.last。
# 想停用整套就自己建一个 stopped。
A=/Library/Refract/startup; D=/System/Library/LaunchDaemons; L=$A/startup.log
B=$(sysctl -n kern.bootsessionuuid)
say() { echo "$(date +%T) $*" >> $L; sync; }
state() { launchctl print "system/$1" 2>/dev/null | grep -E '^.(state|runs|last exit|last term)' | tr -d '\t' | tr '\n' ';'; }
load() { launchctl bootstrap system "$D/com.apple.$1.plist" 2>/dev/null; }          # 已经载入时报错，无害
# 任务名不一定等于文件名（fontd 是 com.apple.xtyped）
# shortcut: 每个服务后固定停 1.5 秒（试过的值），要缩短得在 1 GB 内存上重新试
start() {
  for s in "$@"; do
    l=$(/usr/libexec/PlistBuddy -c 'Print :Label' "$D/com.apple.$s.plist"); load "$s"
    launchctl kickstart "system/$l" >/dev/null 2>&1; sleep 1.5; say "$s: $(state "$l")"
  done
}

wifi() {
  load wifiFirmwareLoaderLegacy
  n=0
  until ioreg -r -c AppleBCMWLANCore -w0 -d1 | grep -q '"FirmwareLoaded" = Yes'; do
    n=$((n+1)); [ $n -gt 10 ] && { say "Wi-Fi 固件没装上，跳过 Wi-Fi"; return; }; sleep 1
  done
  start securityd securityd_service; sleep 2                    # 要在 airportd 之前：否则它读写不了钥匙串里的密码（-50）
  for s in systemkeychain eapolcfg_auth airportd mDNSResponder mDNSResponderHelper; do load $s; done
  launchctl kickstart system/com.apple.airportd; sleep 4; say "airportd: $(state com.apple.airportd)"
}

# 开 powerd 之前先保证不会睡眠（睡下后能不能唤醒没验证过）：caffeinate 挡自动睡眠，disablesleep 挡手动的。挡不住就不往下走
power() {
  load powerd; sleep 3
  launchctl print system/com.refract.awake >/dev/null 2>&1 || launchctl submit -l com.refract.awake -- /usr/bin/caffeinate -is
  for i in 1 2 3 4 5 6 7 8; do
    sleep 1; a=$(pmset -g assertions 2>&1)
    if echo "$a" | grep -qE '^ *PreventUserIdleSystemSleep +1' && echo "$a" | grep -qE '^ *PreventSystemSleep +1'; then
      pmset -a disablesleep 1; pmset -a displaysleep 5; sleep 1
      ioreg -rd1 -c IOPMrootDomain -w0 | grep -q '"SleepDisabled" = Yes' && say "睡眠已禁止" || say "注意：手动睡眠没有挡住"
      return 0
    fi
  done
  launchctl bootout system/com.apple.powerd; launchctl remove com.refract.awake; return 1
}

before_login() {
  if grep -q ' begin ' $L 2>/dev/null; then mv -f $L $L.last; else rm -f $L; fi
  [ -e $A/stopped ] && { say "有 stopped：上次开机没走完，或被手动停用"; echo "$B stopped" > $A/state; exit 0; }
  touch $A/stopped; echo "$B begin" > $A/state; say "$B begin "
  n=0
  until [ $n -ge 60 ] || { launchctl print system/com.apple.opendirectoryd 2>/dev/null | grep -q 'state = running' && id root >/dev/null 2>&1; }; do
    n=$((n+1)); sleep 1
  done
  sleep 20; say "基本服务就绪（$n 秒）"
  wifi
  start coreservices.launchservicesd coreservicesd lsd runningboardd tccd.system colorsyncd colorsync.displayservices \
    securityd securityd_service hidd UserEventAgent-System sysmond coreservices.appleevents fontd mbsystemadministration apsd InstallerProgress
  power || { say "挡不住睡眠，停在这里"; exit 0; }
  for s in security.authhost security.agent.login CoreAuthentication.daemon; do load $s; done       # 用到时由 launchd 拉起
  launchctl bootout system/com.apple.ReportCrash.Root 2>/dev/null; sleep 2
  launchctl bootstrap system $A/com.apple.ReportCrash.Root.plist
  start audio.coreaudiod corebrightnessd fseventsd
  for s in FileCoordination revisiond DesktopServicesHelper; do load $s; done        # 废纸篓要用，第一次请求时由 launchd 拉起
  launchctl setenv JavaScriptCoreUseJIT 0                       # 内核不给 JIT 内存，见 jsc.py
  load WindowServer
  # shortcut: libmalloc 的 medium 区在这个内核上会崩（free_medium），关掉绕开；原因查清后去掉
  launchctl debug system/com.apple.WindowServer --environment MallocMediumZone=0
  launchctl kickstart system/com.apple.WindowServer; sleep 7
  load loginwindow; load logind
  sleep 25; say "WindowServer: $(state com.apple.WindowServer)"
  # loginwindow 由 logind 拉起，launchd 里一直是 waiting，只能看进程
  launchctl print system/com.apple.WindowServer | grep -q 'state = running' && pgrep -x loginwindow >/dev/null || { say "登录窗口没起来"; exit 0; }
  rm $A/stopped; echo "$B login" > $A/state; say "登录窗口就绪"
}

after_login() {
  until u=$(stat -f %u /dev/console) && [ "$u" -ge 501 ] && pgrep -u "$u" -x Finder >/dev/null; do sleep 3; done
  say "用户 $u 已登录"; sleep 20
  launchctl bootstrap system $D/com.apple.appleh13camerad.plist
  start corebrightnessd
  if /bin/sh $A/disks.sh >> $L 2>&1; then start FileCoordination revisiond storagekitd diskmanagementd DesktopServicesHelper
  else say "没开磁盘服务：废纸篓和 DMG 不能用"; fi
  echo "$B done" > $A/state; say "完成"
  # 蓝牙最后开，单独一道保险：开它时死机的话，下次开机跳过，再下次重试
  T=$A/bluetooth-stopped
  [ -e $T ] && { say "上次开蓝牙时断了，这次跳过"; rm -f $T; return; }
  touch $T; sync
  r=$(perl -e 'alarm 150; exec @ARGV' /bin/sh $A/bluetooth.sh 2>&1); say "蓝牙: $(echo "$r" | tail -1)"
  sleep 30; rm -f $T; sync
}

# 脚本若因内存不足被杀，launchd 会再拉起：同一次开机绝不重做登录前那一段，logind 只能起一次
case "$(cat $A/state 2>/dev/null)" in
  "$B login") say "被打断后继续"; after_login;;
  "$B "*) say "这次开机已经跑过";;
  *) before_login; after_login;;
esac
exit 0
