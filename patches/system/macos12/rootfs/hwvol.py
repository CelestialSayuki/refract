"""refract-hwvol（hwvol.c）：事件驱动地保持 Hardware 卷挂在 /System/Volumes/Hardware（launchd 配置见 firstboot.hardware_volume）。

cdhash 并入信任缓存（trustcache.build 的系统层模块表）。
"""
from pathlib import Path

from patches.system.macos12.rootfs import ios_binary, layer

SRC = Path(__file__).with_name("hwvol.c")
BINARY = "/usr/libexec/refract-hwvol"


@layer.overlay("macos-hwvol", SRC)
def build(ctx, root):
    return [ios_binary.sign(layer.compile(SRC, root / BINARY.lstrip("/")), identifier="com.refract.hwvol")]


def install(ctx):
    ctx.ssh.deploy_path(str(build(ctx)[0]), "/mnt6", uid=0, gid=0)
