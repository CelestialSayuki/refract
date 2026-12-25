#!/bin/sh
# 在 Mac 上编译 OpenGL 自检程序：tools/gl_selftest/build.sh [输出文件]，默认放在 build/gl_selftest（不入库）。
# 同一目录下另编一份 glvm_relay.dylib，配 GL_SELFTEST_RELAY 用：不重装系统就试新的 GL 插件中继（见 relay.m）。
set -eu
here=$(cd "$(dirname "$0")" && pwd)
out=${1:-"$here/../../build/gl_selftest"}
mkdir -p "$(dirname "$out")"
# A8X 没有 LSE/PAC/fp16，必须按 A8 生成代码
xcrun clang -arch arm64 -mcpu=apple-a8 -mmacosx-version-min=12.0 -O2 -Wall -Wextra -Wno-four-char-constants \
    -framework OpenGL -framework IOSurface -framework CoreFoundation -framework Foundation -framework Metal \
    -fno-objc-arc -fblocks "$here/gl_selftest.c" "$here/trace.m" "$here/relay.m" -o "$out"
relay=$(dirname "$out")/glvm_relay.dylib
xcrun clang -arch arm64 -mcpu=apple-a8 -mmacosx-version-min=12.0 -O2 -Wall -Wextra -dynamiclib \
    "$here/../../patches/device/t7001/macos12/impl/rootfs/glvm_relay.c" -o "$relay"
codesign -s - -f "$out" "$relay"
echo "$out"
echo "$relay"
