#!/bin/sh
# 在 Mac 上编译 OpenGL 自检程序：tools/debug/gl_selftest/build.sh [输出文件]，默认放在 build/gl_selftest（不入库）。
set -eu
here=$(cd "$(dirname "$0")" && pwd)
out=${1:-"$here/../../../build/gl_selftest"}
mkdir -p "$(dirname "$out")"
# A8X 没有 LSE/PAC/fp16，必须按 A8 生成代码
xcrun clang -arch arm64 -mcpu=apple-a8 -mmacosx-version-min=12.0 -O2 -Wall -Wextra -Wno-four-char-constants \
    -framework OpenGL -framework IOSurface -framework CoreFoundation -framework Foundation -framework Metal \
    -fno-objc-arc -fblocks "$here/gl_selftest.c" "$here/trace.m" -o "$out"
codesign -s - -f "$out"
echo "$out"
