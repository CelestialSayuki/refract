"""/.vol/<卷号>/<文件号>：按编号打开文件（CONFIG_VOLFS），macOS 内核有，iOS 内核没编进来。

macOS 用户态还在用它：AppleFSCompression 写压缩文件时打开 /.vol/<卷>/<文件>/..namedfork/rsrc，打不开就只留下
空文件，却照样返回成功。ditto --hfsCompression、安装器装 .pkg 都会这样：命令行工具 14.2 装完，13 万个文件里
有 2.7 万个是空的。

做法：namei 从用户态拷路径的那次调用换成 volfs.c 的 refract_volfs_copyin，开头是 /.vol/ 就在同一个缓冲区里换成
真实路径，查真实路径用内核现成的 fsgetpath_internal（带 MACF 检查，和 fsgetpath(2) 一样）。放不下时返回
ENAMETOOLONG，namei 自己会换大缓冲区重来。和 xnu 的差别：查找途中文件被改名时不重试。

依据：sysent[427]（fsgetpath）→ fsgetpath_extended，里面依次调用 vfs_context_current 和 fsgetpath_internal；
0xfffffff0072fff74 前面是 ni_segflg、ni_dirp、cn_pnbuf、cn_pnlen 的读取，后面比较 ENAMETOOLONG，是 namei 的 copyinstr。
"""
import struct
from pathlib import Path

from patches.lib.epitaxy import isa
from patches.lib.kernel import kcc
from patches.lib.kernel.cave import allocate_hook, allocate_prelink, allocate_section_padding
from patches.lib.kernel.step import KernelStep

SITE = 0xfffffff0072fff74
SYMBOLS = {"bcopyinstr": 0xfffffff007137a7c, "vfs_context_current": 0xfffffff00732caa8,
           "fsgetpath_internal": 0xfffffff007315818}
CALLS = ((SITE, "bcopyinstr"), (0xfffffff007322b18, "vfs_context_current"), (0xfffffff007322bcc, "fsgetpath_internal"))
AROUND = {0xfffffff0072fff64: 0x910183E3, 0xfffffff0072fff88: 0x7100FF1F}      # add x3, sp, #0x60；cmp w24, #63


def _allocate(kernel, size):
    for allocate in (allocate_hook, lambda k, n: allocate_prelink(k, n, near=SITE, reach=1 << 27), allocate_section_padding):
        try:
            return allocate(kernel, size)
        except ValueError:
            pass
    raise ValueError("内核里没有放 volfs 的地方")


class Volfs(KernelStep):
    id = "kc.volfs"
    feature = "macos"
    note = "/.vol/<卷号>/<文件号> 路径（压缩拷贝、.pkg 安装要用）"

    def edit(self, ctx, ed):
        kernel, data = ed.kernel, ed.data
        word = lambda va: struct.unpack_from("<I", kernel.read(va, 4))[0]
        for va, name in CALLS:
            if isa.branch_target(word(va), va) != SYMBOLS[name]:
                raise ValueError(f"{va:#x} 调用的不是 {name}")
        for va, expected in AROUND.items():
            if word(va) != expected:
                raise ValueError(f"namei 指纹不符 @ {va:#x}")
        objs = kcc.compile_sources([Path(__file__).with_name("volfs.c")], Path(ctx.wk("volfs")), cflags=("-Os", "-ffixed-x18"))
        size = len(kcc.link(objs, SITE & ~0xfff, 0, SYMBOLS)[0])
        base = _allocate(kernel, size)
        code, data_size, labels = kcc.link(objs, base, 0, SYMBOLS)
        if data_size:
            raise ValueError("volfs 不该有可写数据")
        offset = kernel.offset(base, len(code))
        if any(data[offset:offset + len(code)]):
            raise ValueError("cave 区域不是全零")
        data[offset:offset + len(code)] = code
        struct.pack_into("<I", data, kernel.offset(SITE, 4), isa.bl(SITE, labels["refract_volfs_copyin"]))
        return dict(cave=hex(base), code_size=len(code))
