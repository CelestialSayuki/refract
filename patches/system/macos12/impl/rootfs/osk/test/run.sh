#!/bin/sh
# 屏幕键盘的本机测试：显示时机状态机、动画与停靠位置。只在 Mac 上跑，不开窗口、不发按键
#   sh patches/system/macos12/impl/rootfs/osk/test/run.sh
set -e
here=$(cd "$(dirname "$0")" && pwd)
out=$(mktemp -d "${TMPDIR:-/tmp}/osk-test.XXXXXX")
trap 'rm -rf "$out"' EXIT
FW="-framework Cocoa -framework Carbon -framework Security -framework SystemConfiguration -framework QuartzCore -lsqlite3"
for t in visibility motion; do
    # shellcheck disable=SC2086
    xcrun clang -fobjc-arc -mmacosx-version-min=12.0 -I"$here/.." "$here/$t.m" "$here/../osk_visibility.m" $FW -o "$out/$t"
    "$out/$t"
done
