#!/bin/sh
# 开蓝牙：BlueTool 给芯片装固件 → 内核接手串口 → bluetoothd → 蓝牙音频。最后一行是结果
T=/Library/Refract/bluetooth; D=/System/Library/LaunchDaemons; G=/Library/Refract/startup/bluetooth.log
has() { ioreg -rc "$1" -d1 -w0 2>/dev/null | grep -q "class $1"; }
audio() {
  launchctl print system/com.apple.bluetoothaudiod >/dev/null 2>&1 && return
  launchctl bootstrap system $D/com.apple.audio.AudioComponentRegistrar.daemon.plist 2>/dev/null      # SBC 编码器由它登记
  # coreaudiod 只在启动时向 bluetoothd 登记一次，要在它之后重启
  launchctl bootstrap system $D/com.apple.bluetoothaudiod.plist && launchctl kickstart -k system/com.apple.audio.coreaudiod
}
has IOBluetoothHCIController || { echo "内核里没有蓝牙驱动"; exit 1; }
has IOBluetoothHostControllerUARTTransport && { audio; echo "已经开着"; exit 0; }
# 芯片不答时 BlueTool 会一直等，用 perl 限时
perl -e 'alarm 40; exec @ARGV' $T/BlueTool -F boot < /dev/null > $G 2>&1; r=$?
[ $r = 0 ] && ! grep -qiE 'error|fail|unable|timed? ?out' $G || { echo "固件没装上（$r），见 $G"; exit 2; }
$T/bluetooth-ready || { echo "内核没有接手"; exit 3; }
n=0; until has IOBluetoothHostControllerUARTTransport; do n=$((n+1)); [ $n -gt 10 ] && { echo "固件已装，驱动没起来"; exit 4; }; sleep 1; done
launchctl bootstrap system $D/com.apple.bluetoothd.plist 2>/dev/null
launchctl kickstart system/com.apple.bluetoothd; sleep 5
audio
echo "已打开"
