#!/bin/sh
# 在 Mac 上编译 spp3 离线试算程序：tools/spp3_check/build.sh [输出文件]，默认放在 build/spp3_check（不入库）。
set -eu
here=$(cd "$(dirname "$0")" && pwd)
out=${1:-"$here/../../build/spp3_check"}
mkdir -p "$(dirname "$out")"
# A8X 没有 LSE/PAC/fp16，必须按 A8 生成代码
xcrun clang -arch arm64 -mcpu=apple-a8 -mmacosx-version-min=12.0 -O2 -Wall -Wextra -Wno-four-char-constants \
    -framework AudioToolbox -framework CoreFoundation "$here/spp3_check.c" -o "$out"
codesign -s - -f "$out"
echo "$out"
