"""回收内存的内核线程不再绑在一个核上，优先级照 macOS。

xnu 的 vm_set_restrictions 在 CPU 不超过 3 个时设 vm_restricted_to_single_processor（注释说是为了让相机启动不被
抢占）：vm_pageout_scan、压缩线程、换出触发线程绑在同一个核上，vm_pageout_scan 平时的优先级也从 91（BASEPRI_VM）
降到 4（vps_dynamic_priority_enabled），要等有人缺页才被顶上去。A8X 有 3 个核，正好落进这一档；Mac 都超过 3 个。
macOS 的 App 把 3 个核占满时它抢不到时间：VS Code 启动时，空闲内存只剩 8–20 MB，申请 1 MB 要等几秒（最长量到 8.5 秒），
这期间交换区几乎没有写入。

改法：判断 CPU 数的 cset 改成 mov w9, #0，等于 vm_restricted_to_single_processor=0；boot-args 里写了仍以它为准。
"""
import struct

from patches.lib.kernel.step import KernelStep

SITE = 0xfffffff00719956c
WORDS = (0x7100129F, 0x1A9F27E9, 0x7100001F, 0x1A880128)    # cmp w20, #4；cset w9, lo；cmp w0, #0；csel w8, w9, w8, eq
NEW = 0x52800009                                            # mov w9, #0


class VmAllCpus(KernelStep):
    id = "kc.vm_all_cpus"
    feature = "macos"
    note = "回收内存的线程不绑在一个核上，优先级照 macOS（内存紧张时不再卡几秒）"

    def edit(self, ctx, ed):
        kernel, data = ed.kernel, ed.data
        if struct.unpack("<4I", kernel.read(SITE - 4, 16)) != WORDS:
            raise ValueError(f"vm_set_restrictions 指纹不符 @ {SITE:#x}")
        struct.pack_into("<I", data, kernel.offset(SITE, 4), NEW)
