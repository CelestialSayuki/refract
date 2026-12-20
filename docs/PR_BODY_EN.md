# Suggested PR title

`docs(n56): add iPhone 6 Plus iOS 16.7.16 field report (first boot works, repeat boot does not)`

## Purpose

Add a field report from a real iPhone 6 Plus to document the full boundary of `n56-ios16`: **installation, first boot and activation succeeded, but repeat boot after setup failed and the device was eventually retired.** The goal is to help maintainers and users of old devices distinguish "boots once" from "usable daily", and to record recovery/rollback lessons alongside the success.

This is a **documentation-only** PR. It does not change code, features or signing behavior.

## Proposed changes

- Add `docs/n56/ios16-iphone6plus-field-report.md` (the Chinese report in this pack; an English version can be provided on request).
- Optional: add the short note from `upstream-16-addendum.md` near "Known issues" in `docs/n56/16.md`.
- Optional: attach the evidence screenshots to the PR discussion, or add them under `docs/n56/assets/` if desired.
- No existing feature claims are changed.

## Test device

- iPhone 6 Plus (`iPhone7,1` / `n56ap`, A8/T7000, 16 GB)
- Original system: iOS 12.5.8 (16H88)
- Target: iOS 16.7.16 (20H392) — tvOS 16.6 kernel + iPhone 8 Plus 16.7.16 userland
- Host: Windows 11 + WSL2 Ubuntu 24.04 (no physical Mac); build/install mostly in WSL, checkm8 on native Windows
- ECID/UDID/serial numbers are omitted from this public version and can be provided privately.

## Results

**Verified**
- Installed to s4/s5 (`System16`/`Data16`), Data encrypted, rootless palera1n.
- First boot reached normal mode; setup and activation completed.
- i4Tools/AMDS on Windows read `ProductVersion=16.7.16`, `BuildVersion=20H392` and `ActivationState=Activated`.
- About 14.9 GB visible internal storage, with ~2.57 GB free.

**Not working / unresolved**
- After first setup, multiple reboots hung during early kernel initialization. Verbose logs stopped at different points (`AppleKeyStoreTest`, then `AGX`); a later SSHRD iOS 12.5.8 kernel stopped at `AppleDieTempController::cpuPerfControllerArrivelHandler: boot_dVF_Factor 0x00010000` without a panic, and USB never enumerated.
- The Sileo app bundle seal could not be rebuilt on Linux. The install used file-level ad-hoc signing and skipped bundle verification; Sileo launch was not verified.
- No local rollback: the original s1 iOS 12 was formatted to make room for s4/s5 on the 16 GB device.
- Later attempts to restore iOS 12.5.8 failed: two Windows i4Tools Erase restores completed the Recovery Restore Phase but disconnected before RestoreOS and eventually reported 4045; WSL idevicerestore could not observe the iBSS re-enumeration over USB/IP; the device was finally retired.
- Baseband/telephony, camera, Bluetooth, long standby and other features were not fully validated on this unit; this report does not claim they are verified.

## Solved issues recorded in the report

- Host-side Linux build adaptations: full iPhoneOS 16.5 SDK + IOKit TBD/headers, xcrun/codesign/install-name-tool shims, KPF Mach-O→ELF symbol handling, tweaks/ellekit, 7z/HFSX symlink workaround.
- The checkm8 boot chain on native Windows: gaster/openra1n → USB re-enumeration → PWND/WinUSB → `dfu-clear-reset` → iBSS → iBEC/Recovery → bootx; this produced the first successful boot.
- Key lessons: tool stdout success is not device state; do not re-run destructive stages after a failed install; use `-v` kernel logs early instead of guessing from PWND/IBFL.

## Questions for maintainers

1. Would you add a short "community field report / validate repeat boots" note to the iOS 16 section of `docs/n56/16.md`? This is one unit and may be affected by battery/power or a device-specific early-boot state, so we do not blame a specific Refract patch, but it is relevant before calling the system usable daily.
2. Is the no-Mac Linux build adaptation useful? This PR is documentation only; the SDK/xcrun/codesign/KPF/tweaks work could become a follow-up code PR.
3. Is there a plan for the Sileo full bundle seal? The Linux build can only sign individual Mach-O files and does not verify the full bundle.
4. Would you like a note about the Windows-native checkm8 path? It worked here but required repeated driver/service management and is not a recommended first-class path.

## AI-assisted setup

Section 4 of the report describes an AI-assisted host configuration workflow (the agent drove shell/file/USB-state checks; the human handled physical DFU, first setup, and screen observation). If this belongs outside the upstream documentation, I can split it into a separate discussion or blog post.

## A closing note on old devices

Old devices are worth a careful experiment, but not at the cost of your only data, your only rollback path, or all your time. This experiment did get iOS 16.7.16 running on a 2014 iPhone 6 Plus; it also showed its limits clearly. **Keep a fallback, test repeated reboots, and only then decide whether an experiment can be a daily driver.** When it can no longer wake up, letting it rest is a responsible ending too.

---

*If the maintainers prefer a different directory structure, filename, or a full English version of the report, I can adjust after review.*
