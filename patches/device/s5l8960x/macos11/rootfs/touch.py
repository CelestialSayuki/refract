"""触摸屏：固件（mtprops）与 mtmergeprops 取自原机 12.5.8，HID 插件与 J81 / J85 的 macOS 12 同一份（touch_plugin.c）。

14.8 内核的 AppleMultitouchN1SPI 是"HID Bootloadable"，等用户态给固件：mtmergeprops 按 mt-merge-personality 把 mtprops 里的
那份字典 setProperties 进去，随后 WindowServer 载入 IOCFPlugInTypes 指的插件，灌固件、出触摸。macOS 两样都没有。
WindowServer 沙盒只放行 Mac 触控板的用户客户端，iOS 驱动的另加。
"""
import plistlib
import shutil
from pathlib import Path

from patches.device.s5l8960x.macos11.rootfs.common import AUTO, MACOS_MIN, TARGET
from patches.system.macos12.rootfs import ios_binary, layer

SOURCE = Path(ios_binary.__file__).with_name("touch") / "touch_plugin.c"
PLUGIN = "System/Library/Extensions/AppleMultitouchSPI.kext/PlugIns/MultitouchHID.plugin"
MAC_PLUGIN = "System/Library/Extensions/AppleMultitouchDriver.kext/Contents/PlugIns/MultitouchHID.plugin"
FACTORY = "5F1C2E7A-3B4D-4E8F-9A10-2B3C4D5E6F70"         # 独立的 CFPlugIn 工厂，避免撞上系统妙控板插件
HID_TYPE = "0516B563-B15B-11DA-96EB-0014519758EF"
FIRMWARE = "usr/share/firmware/multitouch"
MERGE = "usr/libexec/mtmergeprops"
MERGE_PLIST = "com.apple.mtmergeprops.plist"
SANDBOX = "System/Library/Sandbox/Profiles/com.apple.WindowServer.sb"
SANDBOX_RULE = ('\n;; refract: iOS 内核的触摸屏驱动\n'
                '(allow iokit-open (iokit-registry-entry-class "AppleMultitouchSPIUserClient"))\n'
                '(allow iokit-set-properties (iokit-registry-entry-class "AppleMultitouchN1SPI"))\n')


@layer.overlay("touch")
def build(ctx, root):
    native, mac = Path(ctx.mount_rootfs(ctx.native)), Path(ctx.mount_userland())
    for name in (FIRMWARE, MERGE, f"{AUTO}/{MERGE_PLIST}", SANDBOX):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(native / FIRMWARE, root / FIRMWARE)
    shutil.copyfile(native / "System/Library/LaunchDaemons" / MERGE_PLIST, root / AUTO / MERGE_PLIST)
    (root / SANDBOX).write_text((mac / SANDBOX).read_text() + SANDBOX_RULE)
    merge = root / MERGE
    shutil.copyfile(native / MERGE, merge)
    # 依赖里的 Foundation、CoreFoundation 在 macOS 是 Versions/C、Versions/A，平铺路径由符号链接接住
    ios_binary.retarget(merge, {path: path for path in ios_binary.loads(merge)}, minimum=MACOS_MIN)
    merge.chmod(0o755)

    info = plistlib.loads((mac / MAC_PLUGIN / "Contents/Info.plist").read_bytes())
    if info["CFBundleExecutable"] != "MultitouchHID":
        raise ValueError("macOS 触控插件结构变化")
    info.update(CFBundleIdentifier="com.refract.MultitouchHID.touch", CFPlugInFactories={FACTORY: "IOHIDPlugInFactory"},
                CFPlugInTypes={HID_TYPE: [FACTORY]})
    layer.compile(SOURCE, root / PLUGIN / "Contents/MacOS/MultitouchHID", *TARGET, "-bundle", frameworks=("CoreFoundation", "IOKit"))
    (root / PLUGIN / "Contents/Info.plist").write_bytes(plistlib.dumps(info))
    return [ios_binary.sign(merge, ios_binary.entitlements(native / MERGE)), ios_binary.sign(root / PLUGIN)]


class Touch(layer.Layer):
    id = "rootfs.touch"
    note = "触摸屏固件、mtmergeprops 与 HID 插件，WindowServer 沙盒放行触摸驱动"
    build = staticmethod(build)
