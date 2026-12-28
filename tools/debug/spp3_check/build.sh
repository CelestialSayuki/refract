#!/bin/sh
# 在 Mac 上编译两个离线试算程序：tools/debug/spp3_check/build.sh [输出目录]，默认放在 build/（不入库）。
#   spp3_check   只试插件      graph_check   试整张 DSP 图
set -eu
here=$(cd "$(dirname "$0")" && pwd)
out=${1:-"$here/../../../build"}
mkdir -p "$out"
# A8X 没有 LSE/PAC/fp16，必须按 A8 生成代码
flags="-arch arm64 -mcpu=apple-a8 -mmacosx-version-min=12.0 -O2 -Wall -Wextra -Wno-four-char-constants -framework AudioToolbox"
xcrun clang $flags -framework CoreFoundation "$here/spp3_check.c" -o "$out/spp3_check"
xcrun clang $flags -fobjc-arc -framework Foundation "$here/graph_check.m" -o "$out/graph_check"
codesign -s - -f "$out/spp3_check" "$out/graph_check"
echo "$out"
