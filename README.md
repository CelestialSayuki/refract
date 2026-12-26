# Linux host support + iPhone 6 (N61) iOS 16 port

This adds two things to the iOS 16 flow:

1. **Running the whole install from a Linux host** — no Mac required for the iOS 16 (16.7.16 / 20H392) path.
2. **iPhone 6 (N61AP)** as an iOS 16 target. The existing port targeted the iPhone 6 Plus (N56AP); this generalises the model-specific code so N61 works too.

Related to #84 (SSH ramdisk runs but the host doesn't detect it) — see "Notes on #84" below.

## What's verified

- All 250 unit tests pass on Linux (`python -m unittest discover -s core`).
- A real **iPhone 6 (N61AP, 64 GB)** booted **iOS 16.7.16** end-to-end from a Linux host (Ubuntu), no Mac in the loop: gaster pwn → SSH ramdisk → volumes → rootfs → patch-rootfs → build → boot.

## Linux host support

Replaces the macOS-only host tooling with Linux equivalents, each behind a `sys.platform` guard so macOS behaviour is unchanged:

- `xcrun` / `install_name_tool` — shims mapping to `clang` / `ld64.lld` (`tools/xcrun`, `tools/install_name_tool`), SDK located via `$REFRACT_IOS_SDK` or `tools/sdks/`.
- `tools/fetch_ios_sdk.sh` — fetches a pinned `iPhoneOS16.5.sdk` (theos/sdks).
- `codesign` — extended `tools/codesign` (ldid-based): `-i/--identifier`, bundle sealing, page hashes, ad-hoc flag.
- `hdiutil` — `core/dmg.py` mounts rootfs DMGs with `apfs-fuse` (and `7z` for HFS+ donor images) on Linux; macOS still uses `hdiutil`.
- decmpfs — `core/decmpfs.py` no longer touches Darwin-only `st_flags` on Linux (apfs-fuse already decompresses transparently; `enabled()` is false, so files are handled as plain `tar`).
- `tools/palera1n-kpf` — builds the kernel patcher on Linux (Linux clang target, compat headers, `llvm-nm`/ELF symbol handling).
- `core/vendor.py` + `tools/build_apfs_fuse.py` / `tools/build_ldid.py` — rebuild bundled binaries when the vendored ones have missing libraries (e.g. Ubuntu 24.04 `libfuse3.so.4`). (The vendored binaries themselves are not modified in this PR.)

## iPhone 6 (N61) model generalisation

The iOS 16 patches previously hard-coded N56 in several places. These are now resolved per device:

- `patches/device/t7000/impl/model.py` `device_model(ctx)` returns the target's model (N61 for iPhone 6) and **refuses to default to N56** — a missing model raises instead of silently applying N56 values and patching wrong.
- `core/context.py` sets `REFRACT_NATIVE_BOARD` process-wide from the target's native profile, so native-kernel paths and the Wi-Fi firmware prefix resolve correctly (N61 → `tempranillo`, not N56 → `barbera`).
- `patches/device/t7000/ios16/impl/kc/port_audio15.py` and `port_vibration.py` read the native board from the environment instead of a hard-coded `.../n56/kernel.raw` (this was the `FileNotFoundError: .../ios15-19H422/n56/kernel.raw` crash on N61).
- `patches/device/t7000/models/n61.py` carries the N61 parameters (Wi-Fi, touch `multi-touch,n61`, thermal `N61AP`, telephony product values, capability flags).

Features gate on per-model `READY_MODELS` flags and **skip with a warning** when a model isn't ready, rather than applying N56 data — so an incomplete feature never silently patches the wrong values.

## Slot-safety guard for iOS 16

iOS 16's boot chain (`dt.boot_volumes` → `validate_slices`) only binds system/data to **independent slots s3–s100**; an overwrite install to s1/s2 writes the rootfs but can't bind the boot volumes. Previously the default placement was "overwrite", so `all --system new:16` with no `--slices` would write ~8 GB over the original system and only fail at the final build step.

- `ports/n61.py` marks iOS 16 `overwrite_supported: False`, so the default placement is now independent (non-destructive).
- `refract.py` rejects an explicit `--slices 1/2` for iOS 16 at slice-resolution — in seconds, before the multi-hour write — with a message pointing to `--slices 4/5`.

## Known limitations (not done in this PR)

- **Motion sensors are not ported for N61 on iOS 16** (`MOTION_16_READY = False`). The motion step skips with a warning; accelerometer/gyro/compass won't work until the N61 iOS 16 motion values are extracted from N61 firmware.
- **Several N61 constants are unverified against an N61 IPSW** (carried from a fork; there's no N61 iOS 16 IPSW to diff against): `NATIVE_KERNEL_SHA256`, `MOTION_SHIFT`, the `COMMCENTER_13` page hash, and some Wi-Fi firmware digests. They are consistent with a successful boot but have not been checked against Apple's N61 firmware.
- **16 GB devices**: on Linux the rootfs is written uncompressed (apfs-fuse decompresses on the way in), so an independent iOS 16 install (~8 GB rootfs + cryptexes) is unlikely to fit alongside the original system on a 16 GB iPhone 6. 64 GB or larger recommended.
- **checkm8/gaster on Linux** can be timing-sensitive; a fresh DFU entry, a USB 2.0 port, and a slightly raised `USB_TIMEOUT` make it reliable.

## Notes on #84 (ramdisk runs, host doesn't detect it)

On Linux this was a conflict between the system `usbmuxd` and refract's own copy — the system daemon keeps respawning and grabs the device. Masking it for the session resolves it:

```
sudo systemctl mask --runtime --now usbmuxd.service usbmuxd.socket
sudo pkill -x usbmuxd
```

(Also `sudo modprobe -r apple-mfi-fastcharge` if present.) This PR makes the rest of the Linux flow work; the usbmuxd conflict itself is environmental and is documented here rather than code-fixed
