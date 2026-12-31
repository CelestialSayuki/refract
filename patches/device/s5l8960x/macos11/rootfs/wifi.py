"""Wi-Fi：BCM4324 固件与 12.5.8 的 wifiFirmwareLoaderLegacy。

内核里的 AppleBCMWLANCoreLegacy 停在等固件（FirmwareLoaded = No）；macOS 自带的 wifiFirmwareLoader 选择子 2 的参数是 0x1c 字节，
旧驱动要 0x30，用不了。固件送进去后网卡才出现，连接由 airportd 管（kc.wlan 放行）。启动次序见 startup/startup.sh。
"""
import shutil
from pathlib import Path

from patches.device.s5l8960x.macos11.rootfs.common import MACOS_MIN
from patches.device.s5l8960x.rootfs.wifi_firmware import DIRECTORY, LOADER, LOADER_PLIST
from patches.system.macos12.rootfs import ios_binary, layer


@layer.overlay("wifi")
def build(ctx, root):
    native, loader = Path(ctx.mount_rootfs(ctx.native)), root / LOADER
    shutil.copytree(native / DIRECTORY, root / DIRECTORY)
    for name in (LOADER, LOADER_PLIST):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(native / name, root / name)
    # 平铺的框架路径在 macOS 由符号链接接住
    ios_binary.retarget(loader, {path: path for path in ios_binary.loads(loader)}, minimum=MACOS_MIN)
    loader.chmod(0o755)
    return [ios_binary.sign(loader, ios_binary.entitlements(native / LOADER))]


class Wifi(layer.Layer):
    id = "rootfs.wifi"
    note = "BCM4324 固件与 wifiFirmwareLoaderLegacy"
    build = staticmethod(build)
