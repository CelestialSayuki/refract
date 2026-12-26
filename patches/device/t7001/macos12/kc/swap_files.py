"""交换文件数量上限 5 → 32（每个 128 MB：640 MB → 4 GB）。

iPadOS 内核（xnu-8020，CONFIG_JETSAM）把 vm_num_swap_files_config 定死为 VM_MAX_SWAP_FILE_NUM = 5：vm_swap_init 里写入，
vm_swap_create_file 到数就不再建。2 GB 内存的机器跑 macOS 用户态，640 MB 很快写满（上机实测停在 640/640），之后只能靠
jetsam 杀进程。文件按需创建，不用不占空间（VM 卷与 Data 共用容器余量，建不出来时内核照旧报空间不足）。

两处立即数要一起改：
  - vm_swap_init：mov w9, #5 ; str w9, [vm_num_swap_files_config]；
  - vm_compressor_set_size：它在 vm_swap_init 之前跑，config 还是 0，取默认值 5 算压缩段表要给交换留多少段
    （c_segments_limit += 文件数 × 128 MB / 段大小）。只改前一处，段表在约 2.6 GB 处先满。
告警阈值（c_segments_nearing_limit）按“总段数 − 已换出段数”比较，只看内存里的段，不用改。
压缩段的虚拟地址预留随之多 3.4 GB（内核 map 128 GB），段表多约 110 KB。
"""
import struct

from core.patch import Patch
from patches.lib.kernel.image import Kernel

FILES = 32
SITES = (                                       # (地址, 原两条指令)；第一条的立即数换掉
    (0xfffffff0071f4190, (0x528000A9, 0xB9016909), 9),      # mov w9,#5 ; str w9,[x8,#0x168]
    (0xfffffff0077b6d5c, (0x528000AC, 0x1A890189), 12),     # mov w12,#5 ; csel w9,w12,w9,eq
)


class SwapFiles(Patch):
    id = "kc.swap_files"
    layer = "kc"
    feature = "macos"
    settings = {"kernel_more_swap": True}
    switch = "kernel_more_swap"
    requires = ("kc.j81_clean",)
    note = "交换文件上限 5 → 32 个（640 MB → 4 GB）"

    def apply(self, ctx, art):
        kernel = Kernel(art)
        data = bytearray(kernel.data)
        for site, old, reg in SITES:
            off = kernel.offset(site, 8)
            if struct.unpack_from("<2I", data, off) != old:
                raise ValueError(f"{site:#x} 不是预期的交换文件数量代码")
            struct.pack_into("<I", data, off, 0x52800000 | FILES << 5 | reg)
        out = ctx.wk("kc.swap-files.raw")
        with open(out, "wb") as f:
            f.write(data)
        return out
