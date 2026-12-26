#!/bin/sh
# Linux only: fetch the iPhoneOS 16.5 SDK (headers and link stubs) used by tools/xcrun.
# Source: github.com/theos/sdks, pinned commit. Not redistributed with refract.
set -eu
commit=4e758fde09452752d94494591eba65624e4aa56e
name=iPhoneOS16.5.sdk
dest="$(cd "$(dirname "$0")" && pwd)/sdks"
[ -f "$dest/$name/usr/include/stdio.h" ] && { echo "$dest/$name already present"; exit 0; }
mkdir -p "$dest"
work="$(mktemp -d "$dest/.fetch.XXXXXX")"
trap 'rm -rf "$work"' EXIT
git -C "$work" init -q
git -C "$work" remote add origin https://github.com/theos/sdks
git -C "$work" sparse-checkout set "$name"
git -C "$work" fetch -q --depth 1 --filter=blob:none origin "$commit"
git -C "$work" checkout -q FETCH_HEAD
[ -f "$work/$name/usr/include/stdio.h" ] || { echo "SDK incomplete" >&2; exit 1; }
rm -rf "${dest:?}/$name"
mv "$work/$name" "$dest/$name"
echo "installed $dest/$name"
