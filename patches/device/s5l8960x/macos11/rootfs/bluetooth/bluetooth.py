"""蓝牙：12.5.8 的 BlueTool 把固件装进芯片，通知内核（ready.c），再开 macOS 的 bluetoothd。次序在 startup/bluetooth.sh。

macOS 的 bluetoothd 自己不会给这颗芯片装固件。BlueTool 带的脚本会打开串口睡眠，芯片睡下后内核驱动叫不醒它，关掉。
bluetoothd 不写 NVRAM，见 system/macos11/rootfs/fixups.py。
"""
import shutil
from pathlib import Path

from patches.device.s5l8960x.macos11.rootfs.common import MACOS_MIN, TARGET
from patches.system.macos12.rootfs import ios_binary, layer

HERE = Path(__file__).parent
FOLDER = "Library/Refract/bluetooth"
SLEEP = (b"bcm -s 0x01,0x00,0x00,0x01,0x01,0x00,0x01,0x00,0x00,0x00,0x00,0x01",
         b"bcm -s 0x00,0x00,0x00,0x01,0x01,0x00,0x01,0x00,0x00,0x00,0x00,0x01")


@layer.overlay("bluetooth")
def build(ctx, root):
    native = Path(ctx.mount_rootfs(ctx.native)) / "usr/sbin/BlueTool"
    tool = root / FOLDER / "BlueTool"
    tool.parent.mkdir(parents=True)
    shutil.copyfile(native, tool)
    ios_binary.replace_cstring(tool, *SLEEP)
    ios_binary.retarget(tool, {path: path for path in ios_binary.loads(tool)}, minimum=MACOS_MIN)
    tool.chmod(0o755)
    ready = layer.compile(HERE / "ready.c", root / FOLDER / "bluetooth-ready", *TARGET)
    return [ios_binary.sign(tool, ios_binary.entitlements(native)), ios_binary.sign(ready, identifier="com.refract.bluetooth-ready")]


class Bluetooth(layer.Layer):
    id = "rootfs.bluetooth"
    note = "12.5.8 的 BlueTool（关掉串口睡眠）与通知内核的小程序"
    build = staticmethod(build)
