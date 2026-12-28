"""checkra1n 0.12.4 的离线 KPF 与 kerninfo（13/14 共用）。

KPF 在原版 J96 内核上按特征匹配，再叠上已有的通用启动补丁；kerninfo 是用户态要读的 offsetcache，由
bsd_init 里插的一小段代码在运行时按 KASLR 重建后挂到 kernel_task 的 all_image_info 上。
"""
from dataclasses import dataclass
import os
import platform
import struct
import sys
from pathlib import Path

import numpy as np

from core.context import REPO
from core.host import architecture_issue, tool_issue
from core.tools import run
from patches.lib.kernel.image import Editor, Kernel, write_output
from patches.lib.kernel.step import KernelStep
from patches.lib.epitaxy import isa

KERNEL_BASE = 0xfffffff007004000
FLAGS_SIZE = 0x40                       # 32 字节 checkrain-flags + uint32 capability + 补齐，后面接 blob
PUSH = (0xa9bd7be0, 0xa90157f6, 0xa9024ff4)         # 存 x0/x30、x22/x21、x20/x19
POP = (0xa9424ff4, 0xa94157f6, 0xa8c37be0)


@dataclass(frozen=True)
class Layout:
    kernel_task: int
    image_info: tuple           # task_t 的 all_image_info_addr / _size
    data: int                   # 内核不读写的可写零区
    code: int                   # __TEXT_EXEC 里的零区
    hook: int                   # bsd_init 里 publishResource("IOBSD") 之前的 mov x1, #0
    kernel_slide: int = 0       # vm_kernel_slide 变量；0 表示用 adr 现算
    remount: tuple = ()         # APFS 允许用户态重新挂根：(地址, 原指令, 新指令)


LAYOUTS = {
    "ios13": Layout(0xfffffff007091ab8, (0x3c8, 0x3d0), data=0xfffffff0076ea700, code=0xfffffff0076aa828,
                    hook=0xfffffff007490e78, kernel_slide=0xfffffff007096268),
    "ios14": Layout(0xfffffff0070ab030, (0x3f0, 0x3f8), data=0xfffffff007764040, code=0xfffffff0070f8ac4,
                    hook=0xfffffff0074fe784,
                    remount=((0xfffffff00686f1c8, 0xeb08001f, 0xeb00001f),      # cmp x0, x8 (kernel_task) → cmp x0, x0
                             (0xfffffff00686f210, 0x37701280, isa.NOP))),       # tbnz w0, #14 (MNT_ROOTFS)
}


def _kpf(ctx, stock):
    source = Path(REPO) / "tools/checkra1n-kpf/checkra1n/kpf-test"
    if platform.system() == "Linux":
        helper, options = "kpf-test.linux", []
    else:
        helper = "kpf-test.macos"
        # KPF 用不用 JIT 看本机 Python 的 CPU，能靠 Rosetta 跑起来还不够，架构不对就重编
        stale = tool_issue(source / helper) or architecture_issue(source / helper)
        options = [*(["-B"] if stale else []), f"HOST_ARCH={platform.machine()}", f"PYTHON={sys.executable}"]
    run(["make", "-C", str(source), helper, *options, "CFLAGS=-Wno-error=unused-but-set-variable"])
    output = ctx.wk("kc.checkra1n.raw")
    env = dict(os.environ, N56_KPF_OUTPUT=output)
    if platform.machine() != "arm64":
        env["N56_KPF_NOJIT"] = "1"          # 非 arm64 主机改用等价的 C 匹配循环
    run([str(source / helper), "-n", str(stock)], env=env)
    return output


def _merge(stock, generic, patched):
    """KPF 结果叠上通用启动补丁（按指令字；两边改得不一样就报错）。"""
    old, boot, new = (np.frombuffer(Path(p).read_bytes(), "<u4") for p in (stock, generic, patched))
    changed = boot != old
    clash = np.flatnonzero(changed & (new != old) & (new != boot))
    if len(clash):
        raise ValueError(f"KPF 与启动补丁在 {4 * int(clash[0]):#x} 处冲突")
    return np.where(changed, boot, new).astype("<u4").tobytes()


def _blob(layout):
    """offsetcache：总大小、TAILQ 头，然后每项 next / prev / 值 / 名字。kind 决定运行时怎么填值。"""
    entries = (("kernel_slide", 0, "slide"), ("kernel_base", KERNEL_BASE, "address"),
               ("kernel_task", layout.kernel_task, "address"),
               ("kernel_task_offset_all_image_info_addr", layout.image_info[0], "constant"),
               ("kernel_task_offset_all_image_info_size", layout.image_info[1], "constant"),
               ("checkrain-flags", layout.data, "address"), ("jailbreak-capability", layout.data + 0x20, "address"))
    offsets, size = [], 24
    for name, _, _ in entries:
        offsets.append(size)
        size += 24 + len(name) + 1
    at = layout.data + FLAGS_SIZE
    blob = struct.pack("<QQQ", size, at + offsets[0], at + offsets[-1])
    for index, (name, value, _) in enumerate(entries):
        following = at + offsets[index + 1] if index + 1 < len(entries) else 0
        blob += struct.pack("<QQQ", following, at + (offsets[index - 1] if index else 8), value) + name.encode() + b"\0"
    return blob, offsets, entries


def _code(layout, offsets, entries):
    words = list(PUSH)

    def address(rd, target):
        words.extend(struct.unpack("<II", isa.address(layout.code + 4 * len(words), target, rd)))

    def add(rd, rn, value):
        words.append(isa.add_lo12(value, rd, rn))

    def store(rt, rn, offset):
        words.append(0xf9000000 | offset // 8 << 10 | rn << 5 | rt)

    load_x0 = 0xf9400000                                            # ldr x0, [x0]
    if layout.kernel_slide:                                         # x19 = slide
        address(0, layout.kernel_slide)
        words.append(load_x0 | 19)
    else:
        here = layout.code + 4 * len(words)
        words.append(isa.adr(here, here, 19))
        words.extend((0xd2800000 if not part else 0xf2800000) | part << 21 | (here >> 16 * part & 0xffff) << 5 | 20
                     for part in range(4))                          # movz / movk x20, 未滑动的 here
        words.append(0xcb140273)                                    # sub x19, x19, x20
    address(20, layout.data + FLAGS_SIZE)
    for head, offset in ((8, offsets[0]), (16, offsets[-1])):
        add(0, 20, offset)
        store(0, 20, head)
    for index, ((_, value, kind), offset) in enumerate(zip(entries, offsets)):
        add(21, 20, offset)
        if index + 1 < len(offsets):
            add(0, 20, offsets[index + 1])
            store(0, 21, 0)
        else:
            store(31, 21, 0)
        add(0, 20, offsets[index - 1] if index else 8)
        store(0, 21, 8)
        if kind == "slide":
            store(19, 21, 16)
        elif kind == "address":
            address(0, value)
            store(0, 21, 16)
    address(0, layout.kernel_task)
    words.append(load_x0)
    store(19, 0, layout.image_info[1])
    words.append(0xd5033abf)                                        # dmb ishst：先写完 blob 再发布
    store(20, 0, layout.image_info[0])
    return struct.pack(f"<{len(words) + 5}I", *words, *POP, 0xd2800001, isa.RET)     # 补上被换掉的 mov x1, #0


def build(ctx, stock, generic, version):
    layout = LAYOUTS[version]
    kpf = _kpf(ctx, stock)
    Path(kpf).write_bytes(_merge(stock, generic, kpf))
    ed = Editor(Kernel(kpf))
    for site in layout.remount:
        ed.write(*site)
    blob, offsets, entries = _blob(layout)
    ed.place(layout.data, bytes(32) + struct.pack("<I", 3) + bytes(28) + blob)
    ed.place(layout.code, _code(layout, offsets, entries))
    ed.write(layout.hook, 0xd2800001, isa.bl(layout.hook, layout.code))
    return write_output(Path(kpf).parent, "kc.kerninfo.raw", ed.data)


class Checkra1n(KernelStep):
    id = "kc.checkra1n"
    feature = "checkra1n"
    versions = tuple(LAYOUTS)
    after = ("kc.kernel64patcher",)
    note = "checkra1n KPF 与 bsd_init 里的 kerninfo"

    def build(self, ctx, source, work):
        # KPF 要在没改过的原版内核上匹配
        return dict(output_kernel=build(ctx, ctx.wk("kc.stock.raw"), source, ctx.t["version"]))
