"""蓝牙 LE 键盘、触控板重连后光标乱跳：给 BTLEServer 插一条弱依赖 hidmapfix.dylib（ble_hid.m），每次重连都重新读报告描述。

cdhash 并入信任缓存（trustcache.build 的系统层模块表）。
"""
from pathlib import Path

from patches.system.macos12.rootfs import ios_binary, layer

SRC = Path(__file__).with_name("ble_hid.m")
DYLIB = "/usr/libexec/hidmapfix.dylib"


def server(data):
    ios_binary.insert_weak_dylib(data, DYLIB, "BTLEServer")


FIXUPS = {"usr/sbin/BTLEServer": server}


@layer.overlay("macos-blehid", SRC)
def build(ctx, root):
    dylib = layer.compile(SRC, root / DYLIB.lstrip("/"), "-fobjc-arc", "-dynamiclib", "-install_name", DYLIB,
                          frameworks=("Foundation", "CoreBluetooth"))
    return [ios_binary.sign(dylib, identifier="com.refract.hidmapfix")]


def install(ctx):
    ctx.ssh.deploy_path(str(build(ctx)[0]), "/mnt6", uid=0, gid=0)
