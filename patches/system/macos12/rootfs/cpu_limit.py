"""CPU 一直停在 396 MHz：开机后放开 iBoot 的低电量降频。

开机时剩余电量不足 1000 mAh 或低于 5%，iBoot 把设备树 pmgr 的 dvd-factor 从 65536 改成 0，免得弱电池掉电。
ApplePMGR 用它做五个降频系数的初值，取最小的那个。温控的一个由内核放开，其余四个（slowloop、hip、upo、lpm）
在 iPadOS 上归 thermalmonitord，它启动后各写一次；macOS 的 thermalmonitord 没有这些机型的模型，不写，
于是充满电也一直是最低档，直到下次开机。
"""
import plistlib
from pathlib import Path

from patches.system.macos12.rootfs import ios_binary, layer

SRC = Path(__file__).with_name("cpu_limit.c")
BINARY = "usr/libexec/refract-cpu-limit"
PLIST = "System/Library/LaunchDaemons/com.refract.cpu-limit.plist"


@layer.overlay("macos-cpu-limit", SRC)
def build(ctx, root):
    tool = layer.compile(SRC, root / BINARY, frameworks=("CoreFoundation", "IOKit"))
    (root / PLIST).parent.mkdir(parents=True)
    (root / PLIST).write_bytes(plistlib.dumps(dict(Label="com.refract.cpu-limit", ProgramArguments=["/" + BINARY], RunAtLoad=True)))
    return [ios_binary.sign(tool, identifier="com.refract.cpu-limit")]


class CpuLimit(layer.Layer):
    id = "rootfs.cpu_limit"
    note = "低电量开机后 CPU 不再一直停在 396 MHz"
    build = staticmethod(build)
