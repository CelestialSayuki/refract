#!/usr/bin/env python3
"""Run the iOS 16 build steps on Linux without a device, before anything is written to one.

  python tools/linux_ios16_check.py                    tools, SDK and the steps that need no firmware
  sudo python tools/linux_ios16_check.py --firmware    also every host-side step against the real IPSWs

Never opens USB or SSH. --firmware downloads the pinned jailbreak packages and asks before
downloading any missing IPSW. Its output goes to the same caches the install uses.
"""
import argparse
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
from types import SimpleNamespace

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

PACKAGES = ("clang lld llvm make cmake g++ patch git pkg-config unzip curl zstd p7zip-full fuse3 "
            "libfuse3-dev zlib1g-dev libbz2-dev libplist-dev libssl-dev libusb-1.0-0 openssh-client")
failures = []


def step(name, action):
    start = time.time()
    try:
        note = action()
    except KeyboardInterrupt:
        raise
    except BaseException as exc:            # log.die raises SystemExit
        failures.append(name)
        print(f"[FAIL] {name}: {type(exc).__name__}: {exc}", flush=True)
        stderr = getattr(exc, "stderr", None)
        if stderr:
            print((stderr.decode(errors="replace") if isinstance(stderr, bytes) else stderr)[-2000:])
        if not isinstance(exc, (SystemExit, RuntimeError)):
            traceback.print_exc(limit=-4)
        return False
    print(f"[ ok ] {name} ({time.time() - start:.0f}s){': ' + str(note) if note else ''}", flush=True)
    return True


def host_tools():
    missing = [t for t in ("clang", "make", "cc", "patch", "git", "unzip", "curl", "zstd", "ssh",
                           "ssh-keygen", "systemctl", "ldd") if not shutil.which(t)]
    if not any(map(shutil.which, ("7zz", "7z", "7za"))):
        missing.append("7z")
    if not any(map(shutil.which, ("fusermount3", "fusermount"))):
        missing.append("fusermount3")
    if not shutil.which("llvm-nm"):
        missing.append("llvm-nm")
    if missing:
        raise RuntimeError(f"missing: {' '.join(missing)}. Debian/Ubuntu: sudo apt install {PACKAGES}")


def bundled_tools():
    from core import vendor
    folder = REPO / "tools/vendor/linux" / platform.machine()
    for name in ("ldid", "apfs-fuse", "usbmuxd-legacykit"):
        vendor.verify(folder / name)
        missing = vendor.missing_libraries(folder / name)
        if missing:
            raise RuntimeError(f"{name} needs {', '.join(missing)}; install the packages above, "
                               "then run .venv/bin/python tools/setup.py")


def sdk():
    return subprocess.run(["xcrun", "--sdk", "iphoneos", "--show-sdk-path"], check=True,
                          capture_output=True, text=True).stdout.strip()


def kernel_patcher():
    from core.host import architecture_issue, host_arch
    tool = REPO / "tools/palera1n-kpf"
    result = subprocess.run(["make", "-C", str(tool), "palera1n-kpf.macos", "HOST_ARCH=" + host_arch(),
                             "PYTHON=" + sys.executable], capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError((result.stdout + result.stderr)[-1500:])
    issue = architecture_issue(tool / "palera1n-kpf.macos")
    if issue:
        raise RuntimeError(issue)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--device", default="n61", choices=("n61", "n56"))
    parser.add_argument("--firmware", action="store_true", help="also test against the real IPSWs")
    args = parser.parse_args()
    if not sys.platform.startswith("linux"):
        raise SystemExit("this check is for Linux")

    from core import target
    os.environ[target.DEVICE_ENV] = args.device
    ready = step("host tools", host_tools)
    ready &= step("bundled tools", bundled_tools)
    from core.codesign import ensure_path
    ensure_path()
    ready &= step("iPhoneOS SDK", sdk)
    if not ready:
        raise SystemExit("\nFix the items above first.")

    from core.context import Context
    from core.jailbreak_mode import configure
    from patches.device.t7000.ios16.impl.rootfs import paleinfo
    from patches.device.t7000.ios16.impl.rootfs.common import OUT, sign
    from patches.lib import tweaks
    work = Path(tempfile.mkdtemp(prefix="refract-check-"))
    step("kernel patcher (build)", kernel_patcher)
    step("paleinfo", lambda: paleinfo.build(0x82)[1])
    step("systemhook", lambda: tweaks.build_systemhook(work / "hook", "/var/jb", sign)[1])

    if args.firmware:
        t = target.load(args.device + "-ios16")
        configure(t, None)
        ctx = Context(t)
        firmware(ctx, args.device.upper(), work, OUT)
    shutil.rmtree(work, ignore_errors=True)

    if failures:
        raise SystemExit(f"\n{len(failures)} failed: {', '.join(failures)}. Do not install yet.")
    print("\nAll checks passed." if args.firmware else
          "\nTools are ready. Next: sudo .venv/bin/python tools/linux_ios16_check.py --firmware")


def firmware(ctx, model, work, out):
    from patches.device.t7000.ios16.impl.kc import palera1n
    from patches.device.t7000.ios16.impl.rootfs import (activation, agx, backboardd, camera, dsc_resign, lsd,
                                                        motion, oscar, thermal, tweaks)
    from patches.lib.palera1n_upstream import artifacts, sileo

    if not step("jailbreak packages", artifacts.fetch):
        return
    if not step("firmware inputs", ctx.ensure_derived):
        return

    def sileo_package():
        folder = out / "sileo-resealed"
        if folder.exists() and not (folder / "receipt.json").is_file():
            shutil.rmtree(folder)          # left by an interrupted run of this check
        try:
            sileo.prepare(out, artifacts.profile()["artifacts"]["deb_sileo"], artifacts._zstd())
        except BaseException:
            if not (folder / "receipt.json").is_file():
                shutil.rmtree(folder, ignore_errors=True)
            raise

    def patched_kernel():
        fake = SimpleNamespace(t=ctx.t, patch_reports={})
        palera1n._apply(fake, palera1n.STOCK, palera1n.STOCK, work / "kpf")
        return f"{len(fake.patch_reports['kc.palera1n']['patches'])} patch records"

    out.mkdir(parents=True, exist_ok=True)
    step("jailbreak kernel patches on the real kernel", patched_kernel)
    step("Sileo", sileo_package)
    step("lsd", lsd.build)
    step("activation", activation.build)
    step("tweak support", lambda: tweaks.build("rootless")["launchd_cdhash"])
    step("motion", motion.build)
    step("oscar", oscar.build)
    step("backboardd", backboardd.build)
    step("thermal", lambda: thermal.build(model)["cdhash"])
    step("system library cache (slow)", lambda: f"{dsc_resign.build(model)} files")
    try:
        step("graphics driver", lambda: agx.build(ctx.mount_rootfs("j42d")) and None)
        step("camera", lambda: camera.build_plugin() and None)
    finally:
        ctx.close_source_mounts()


if __name__ == "__main__":
    main()
