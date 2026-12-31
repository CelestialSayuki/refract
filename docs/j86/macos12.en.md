# Install and boot macOS Monterey on iPad mini 2 (J86)

This guide covers the **Wi-Fi + Cellular model A1490** (`iPad4,5`, `j86ap`). Check the number on the back against [Apple’s model list](https://support.apple.com/en-us/108043). Models A1489 and A1491 use different boards.

> [!IMPORTANT]
> **Use a USB-A to Lightning data cable for installation and every boot.** If your Mac only has USB-C ports, plug the cable into a USB-C to USB-A adapter or a hub with a USB-A port. A direct USB-C to Lightning connection was unreliable for DFU on the tested setup.

We installed macOS 12.6 (21G115) on one 64 GB J86 that originally ran iOS 12.5.8 (16H88). Setup Assistant completed, the desktop loaded, and Terminal worked. We verified **internet access over Wi-Fi** and SSH over USB. This port is experimental. Cellular data is unsupported. Sleep, wake and thermal management remain unverified.

[Start an installed system](#start-an-installed-system) · [First installation](#first-installation) · [Enter DFU](#enter-dfu) · [Troubleshooting](#troubleshooting)

## Start an installed system

**Use `boot` after each shutdown or restart.** You need the Mac and the Refract folder used for installation. Keep `state/` and `build/` private and backed up. Running `all` again erases the macOS volume, including the files you saved there.

1. Open Terminal in the Refract folder containing `refract.py`.
2. Connect the iPad with the **USB-A to Lightning cable** and [enter DFU](#enter-dfu).
3. Run this command once on the Mac.

```sh
.venv/bin/python refract.py --device j86 --system macos12 boot --allow-experimental
```

Wait for `[7/7]` and `设备已启动` (device started). The Apple logo can stay visible while the interface loads. On first boot, select your language and follow Setup Assistant to create a local account. The name `macos12` identifies the installation in Refract. You choose your own username in macOS.

### Bluetooth keyboard

We verified text input over Bluetooth on one J86 using an Apple Magic Keyboard (Lightning model, product ID `0x0267`). We turned the keyboard on after the desktop appeared.

Older J86 boot images can show the keyboard as connected without accepting keystrokes. If you already installed macOS, update Refract and run this command once on the Mac to include the Bluetooth HID driver.

```sh
.venv/bin/python refract.py --device j86 --system macos12 build --allow-experimental
```

Use the [normal boot command](#start-an-installed-system) on the next start. Your installed system and files stay in place.

### Performance after first login

The J86 has 1 GB of RAM. On the test device, the desktop became sluggish after Wi-Fi connected. Background services including `mobileassetd`, `nsurlsessiond` and `softwareupdated` were active. During one 17-second sample, `vm_stat` showed about 158 MiB of memory pages swapped in and 243 MiB swapped out, with 45 GiB of storage still free.

Give background downloads time to finish, then open one app at a time and keep browser tabs to a minimum. We have yet to measure performance after the downloads finish.

## First installation

> [!WARNING]
> This procedure **replaces iOS on `s1`**. [Back up your iPad on the Mac](https://support.apple.com/en-us/108796) and verify the backup before proceeding. Refract leaves the old encrypted `s2` volume in place, but you may lose access to its contents. The new macOS installation stores the system and your files together on one **unencrypted** volume.

### 1. Prepare the Mac

Use a copy of Refract containing [the J86 device definition](../../devices/j86.py) and [the J86 port](../../ports/j86.py). You need full Xcode with the iPhoneOS SDK, Git, Python 3.10 or later, internet access and a USB-A to Lightning data cable. The three downloads total about 22 GB. Leave additional space for unpacked images and build files.

In Terminal, open the repository root. Run each command there and stop if any command fails. No `sudo` is needed on macOS.

```sh
xcrun --sdk iphoneos --show-sdk-path
git submodule update --init --recursive
tools/bootstrap.sh
.venv/bin/python refract.py --device j86 list --target j86-macos12
mkdir -p ipsw
```

The last Refract command should list the patches for `j86-macos12`. Bootstrap creates a Python 3.12 environment and runs the setup script. Use `.venv/bin/python` throughout, including in new Terminal windows.

### 2. Put all three IPSWs in `ipsw/`

Download the files from Apple using the links below. Keep the original filenames and leave the archives intact. Refract reads them on the Mac.

| Apple download | Filename | Purpose |
| --- | --- | --- |
| [iOS 12.5.8](https://updates.cdn-apple.com/2026WinterFCS/fullrestores/047-28446/9ED122D9-755C-403E-B95E-7C36998B9838/iPad_64bit_12.5.8_16H88_Restore.ipsw) | `iPad_64bit_12.5.8_16H88_Restore.ipsw` | Original J86 firmware |
| [iPadOS 15.8.8](https://updates.cdn-apple.com/2025FallFCS/fullrestores/122-77369/9704B32E-FACF-4595-93E4-E35EDD25E793/iPad_64bit_TouchID_15.8.8_19H422_Restore.ipsw) | `iPad_64bit_TouchID_15.8.8_19H422_Restore.ipsw` | Kernel and shared components |
| [macOS 12.6](https://updates.cdn-apple.com/2022FallFCS/fullrestores/012-40537/0EC7C669-13E9-49FB-BD64-9EECC1D174B2/UniversalMac_12.6_21G115_Restore.ipsw) | `UniversalMac_12.6_21G115_Restore.ipsw` | Monterey system files |

The [firmware catalog](../../ports/ipsw_sources.py) contains the expected SHA-256 checksums. Only the first archive belongs to the iPad mini 2 itself.

### 3. Identify the iPad and save its original firmware

Connect only the target iPad. [Enter DFU](#enter-dfu), then run the following command.

```sh
.venv/bin/python refract.py --device j86 slots identify
```

Refract boots a temporary installation environment called a ramdisk. Text on the iPad is normal. Keep it connected. Check the output for `s1` with `kind=System` and `build=16H88`, plus `s2` named `Data`. If the layout differs, stop here. If `s1` already shows `21G115`, check the [existing installation](#start-an-installed-system) before doing anything else.

```sh
.venv/bin/python refract.py --device j86 slots snapshot
.venv/bin/python refract.py --device j86 slots verify
```

Continue only after `原机快照完整` (original firmware snapshot verified). The snapshot saves device-specific firmware for Refract. Your photos, apps and documents require a separate iPad backup.

### 4. Create the local system record

```sh
.venv/bin/python refract.py --device j86 slots list
```

On a fresh setup, create the record once. The `1/2` layout assigns `s1` to macOS and reserves the number `2`. The SSH setting restricts access to USB.

```sh
.venv/bin/python refract.py --device j86 slots new macos12 --slices 1/2 --setting ssh_usb_only=true
```

If you already have an **uninstalled** `macos12` record for `s1`, skip creation and use `slots set` to apply the same setting.

```sh
.venv/bin/python refract.py --device j86 slots set macos12 --setting ssh_usb_only=true
```

Verify that the record says `macos12`, `s1` and `单卷` (single volume), and that the effective value of `ssh_usb_only` is `True`. If the ID or volume differs, stop before writing to the iPad.

```sh
.venv/bin/python refract.py --device j86 slots list
.venv/bin/python refract.py --device j86 slots settings macos12
```

### 5. Install once and start macOS

> [!CAUTION]
> **The next command erases and recreates `s1`.** Run it only for a fresh installation after verifying both backups. Keep the iPad in the ramdisk and the Mac awake.

```sh
.venv/bin/python refract.py --device j86 --system macos12 all --allow-experimental
```

Refract writes the system, finishes the installation, builds the boot files and starts the boot stage. Wait for `[>] boot`. When you see `需要手动进 DFU` (manual DFU required), [enter DFU again](#enter-dfu) with the cable connected. Leave the running command open. It continues automatically.

Once you reach the language chooser, follow Setup Assistant. For future starts, use [the boot command](#start-an-installed-system).

## Enter DFU

Use these steps when the iPad is in Recovery or the installer requests DFU. Wait until any system writes have finished. If macOS is running, shut it down normally first.

1. Keep the iPad connected with the **USB-A to Lightning data cable**. Close any Finder restore prompt. [Restoring in Finder erases the device](https://support.apple.com/en-us/118107).
2. Hold **Home** and the **top button** together. On the tested J86, holding both for about **two more seconds after the display went black** worked from the cable screen.
3. Release the top button. Keep holding Home for about **10 seconds**, then release it.
4. The screen should stay black. In a second Mac Terminal window, check the USB mode.

```sh
ioreg -p IOUSB -w0 | grep 'Apple Mobile Device'
```

Look for `Apple Mobile Device (DFU Mode)`. A cable graphic and `Recovery Mode` mean the iPad is in Recovery. If Refract is already waiting, it may pick up the device immediately and switch modes.

## Troubleshooting

| Symptom | What to do |
| --- | --- |
| The iPad keeps returning to the cable screen | Use a USB-A to Lightning data cable. On a USB-C Mac, use an adapter or hub with a USB-A port. If this keeps happening, stop the previous boot command and try another port on the Mac with the same cable and adapter. Then [enter DFU](#enter-dfu) again. |
| NumPy reports `cpython-315` and `cpython-312` | Run the command with `.venv/bin/python`. A new shell can select a different Python. |
| `没有系统 macos12` | Refract cannot find the local record. Check the project folder and `slots list`. Create a record only for a fresh installation. |
| `改写 arm64e Mach-O…` stays on screen | Refract is processing thousands of files. Run `find build/systems/macos12/macos-userland -type f \| wc -l` from the repository in another Terminal and compare counts a minute apart. |
| Console text remains on the iPad | Check the Mac terminal. The ramdisk stays visible during installation and after errors. Wait for the manual DFU prompt or address the reported error. |
| Installation and build finished, but the boot failed | Once the previous command has stopped, follow [Start an installed system](#start-an-installed-system). Avoid running two boot commands at once. |

### Resume after the old `Ramdisk.test` error

If an earlier version stopped at `rootfs.finish` with `AttributeError: 'Ramdisk' object has no attribute 'test'`, use the [corrected installer](../../patches/device/s5l8960x/macos12/rootfs/finish.py). Keep the same project folder and the same iPad in the ramdisk. Check that `build/systems/macos12/.checkpoints/@rootfs-stream-complete` exists for this installation. If it is missing, stop and inspect the original error.

```sh
.venv/bin/python refract.py --device j86 --system macos12 patch-rootfs --allow-experimental &&
  .venv/bin/python refract.py --device j86 --system macos12 build --allow-experimental
```

After both commands succeed, [start the installed system](#start-an-installed-system).
