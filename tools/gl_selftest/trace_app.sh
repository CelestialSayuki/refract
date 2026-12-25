#!/bin/sh
# 做一个带跟踪库的程序副本，查真实程序的 OpenGL 问题：trace_app.sh <改写过的主程序> <输出目录>
# 输出 <目录>/{main,libgltrace.dylib}：main 替换设备上 .app 副本的主程序，库放 /Users/Shared/libgltrace.dylib。
# 副本去掉沙盒（跟踪结果写 /Users/Shared/refract-gl-trace.txt），只留摄像头、麦克风的权限。原程序不动。
set -eu
here=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$2"
xcrun clang -arch arm64 -mcpu=apple-a8 -mmacosx-version-min=12.0 -O2 -Wall -Wextra -DGL_SILENCE_DEPRECATION \
    '-DTRACE_OUT="/Users/Shared/refract-gl-trace.txt"' '-DTRACE_SHIM="/Users/Shared/refract-agx-shim-new.dylib"' \
    -fno-objc-arc -fblocks -dynamiclib -install_name /Users/Shared/libgltrace.dylib \
    -framework Foundation -framework Metal -framework IOSurface -framework OpenGL "$here/trace.m" -o "$2/libgltrace.dylib"
codesign -s - -f "$2/libgltrace.dylib"
python3 "$here/trace_app.py" "$1" "$2/main" /Users/Shared/libgltrace.dylib
chmod 755 "$2/main"
cat > "$2/main.entitlements" <<'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>com.apple.security.get-task-allow</key><true/>
<key>com.apple.private.tcc.allow</key><array>
<string>kTCCServiceCamera</string><string>kTCCServiceMicrophone</string><string>kTCCServiceAddressBook</string></array>
</dict></plist>
EOF
codesign -s - -f -i "$(basename "$1" | tr ' ' '-')-trace" --entitlements "$2/main.entitlements" "$2/main"
