"""把原机 12.5.8 的驱动搬进新内核（配置在 native.py），触摸和串口换成原机的参数。引擎一个进程只认一份配置，所以另开进程。"""
import hashlib
import os
import struct
import subprocess
import sys
from pathlib import Path

import numpy as np

from core import firmware
from core.context import REPO
from patches.device.t7000.kc.multitouch import touch
from patches.lib.model import device_model
from patches.lib.kernel.image import Kernel
from patches.lib.parallel import shared

PRODUCT = "kernelcache.ported.raw"
SERIAL = "com.apple.driver.AppleSamsungSerial"
# 串口 FIFO 选择换成 N56 原机的值，和 M8 协处理器通信要靠它：(第几条, iPad 的, 原机的)
UART_FIFO = ((0, 0x52804e28, 0x52803e28),       # mov w8, #0x271 → #0x1f1
             (4, 0x52804c28, 0x52803828),       # mov w8, #0x261 → #0x1c1
             (5, 0x52804829, 0x52803829),       # mov w9, #0x241 → #0x1c1
             (9, 0x52800e2a, 0x52801fea))       # mov w10, #0x71 → #0xff


def build(kernel, out, native):
    """kernel()（要做一阵，和派生数据、布局计划同时算）的结果里加上原机驱动（native 是 native.py 的 REFRACT_NATIVE），返回产物路径。
    引擎会给驱动区扩容，原有内容的地址跟着改好。"""
    command = [sys.executable, "-m", "patches.lib.epitaxy.classes.family_port", "--input", "-", "--out", str(out)]
    with subprocess.Popen(command, cwd=REPO, stdin=subprocess.PIPE, text=True,
                          env={**os.environ, "REFRACT_PORT": "patches.device.t7000.kc.native", "REFRACT_NATIVE": native, "PYTHONDONTWRITEBYTECODE": "1"}) as process:
        try:
            path = str(kernel())
        except BaseException:
            process.kill()
            raise
        process.communicate(path)
    if process.returncode:
        raise subprocess.CalledProcessError(process.returncode, command)
    return Path(out) / PRODUCT


def step(ctx, art, version):
    """13～15 的 kc.native_drivers。"""
    out = build(lambda: art, ctx.wk("native_drivers"), f"{ctx.native}-{version}")
    out.write_bytes(uart_fifo(Kernel(out)))
    out.write_bytes(touch(Kernel(ctx.native_firmware("kernel.raw")), Kernel(out), device_model(ctx)))
    return str(out)


def uart_fifo(kernel):
    code = next(s for s in kernel.ksegments(SERIAL) if s["name"] == "__TEXT_EXEC")
    words, data = np.frombuffer(kernel.read(code["vm"], code["fs"] // 4 * 4), "<u4"), bytearray(kernel.data)
    hits = [i for i in range(len(words) - 10) if all(words[i + k] == old for k, old, _ in UART_FIFO)]
    if len(hits) != 1:
        raise ValueError(f"串口 FIFO 选择不唯一：{hits}")
    for k, _, new in UART_FIFO:
        struct.pack_into("<I", data, kernel.offset(code["vm"] + 4 * (hits[0] + k)), new)
    return data


def donor(model, version, bundle):
    """施主内核：原版底座 + 一个原机驱动，给 16 再从里面搬。配置和两份内核没变就用缓存。"""
    stock = firmware.get({15: "j96-19H422", 16: "j42d-20M73"}[version] + "/kernel.raw")
    native = "-".join((model.lower(), str(version), bundle.rsplit(".", 1)[1]))
    out = stock.parent / native
    kernel, stamp = out / PRODUCT, out / "stamp"
    inputs = Path(__file__), Path(__file__).with_name("native.py"), firmware.get(f"{model.lower()}-16H88/kernel.raw"), stock
    digest = hashlib.sha1(b"".join(f.read_bytes() for f in inputs)).hexdigest()

    def make():
        stamp.unlink(missing_ok=True)
        build(lambda: stock, out, native)
        _trim_code(kernel, bundle)
        stamp.write_text(digest)
    shared(out / "donor.lock", lambda: kernel.exists() and stamp.exists() and stamp.read_text() == digest, make)
    return kernel


def _trim_code(path, bundle):
    """合成时给代码段预留的空位没用完（约 16 KB 零），再搬时按整段占地：段长收到实际末尾。"""
    kernel, data = Kernel(path), bytearray(path.read_bytes())
    at = kernel.offset(kernel.kexts[bundle]["_PrelinkExecutableLoadAddr"]) + 32
    for _ in range(struct.unpack_from("<I", data, at - 16)[0]):
        cmd, size = struct.unpack_from("<II", data, at)
        if cmd == 0x19 and data[at + 8:at + 24].rstrip(b"\0") == b"__TEXT_EXEC":
            vm, length = struct.unpack_from("<QQ", data, at + 24)
            used = (len(kernel.read(vm, length).rstrip(b"\0")) + 15) & ~15
            struct.pack_into("<Q", data, at + 32, used)       # vmsize
            struct.pack_into("<Q", data, at + 48, used)       # filesize
            path.write_bytes(data)
            return
        at += size
    raise ValueError(f"{bundle}: 没有 __TEXT_EXEC")
