"""摄像头：做法与源码同 macOS 12（system/macos12/rootfs/camera.py），H6ISP 取自 iPadOS 14.8（与内核同版）。

launchd 项由 rootfs.startup 在用户登录后载入。
"""
from pathlib import Path

from patches.device.s5l8960x.macos11.rootfs import common
from patches.system.macos12.rootfs import camera as base, ios_binary, layer

SOURCES = [Path(base.__file__).with_name("h6camera") / Path(name).name for name in base.SOURCES]


@layer.overlay("camera", *SOURCES, base.__file__, common.__file__, ios_binary.__file__)
def build(ctx, root):
    hashes = base.build(Path(ctx.mount_rootfs("j96")), Path(ctx.mount_userland()), root, ios_binary.sign, ios_binary.entitlements,
                        (*common.TARGET, "-framework", "VideoToolbox"))
    binary = root / base.H6ISP.lstrip("/")
    common.move_library(ctx, base.H6ISP, binary, root.parent / "work", skip_sections=base.H6ISP_SKIP)
    return [*hashes, ios_binary.sign(binary)]


class Camera(layer.Layer):
    id = "rootfs.camera"
    note = "摄像头守护进程、DAL 插件与 14.8 的 H6ISP"
    build = staticmethod(build)
