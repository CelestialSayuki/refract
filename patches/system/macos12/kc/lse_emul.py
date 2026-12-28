"""macOS 用户态（arm64e 改写后）剩下的 ARMv8.1+/8.2 指令交给内核陷入模拟。

LSE 原子、CAS、LDAPR 之外再加 CASP、RCPC2（LDAPUR/STLUR 族）、LDRAA/LDRAB（keysOff 下就是 LDR），
见 patches/lib/kernel/lse_emul.S 的 LSE_EXT；标量半精度（FEAT_FP16）见 patches/lib/kernel/fp16_emul.c。
cave 优先放 __TEXT_EXEC 末尾的零填充区，放不下就放 prelink 代码区。
"""
from pathlib import Path

from patches.lib.kernel import lse_emul
from patches.lib.kernel.cave import allocate_hook, allocate_prelink, allocate_section_padding
from patches.lib.kernel.image import Kernel


def build(input_path, output_dir, sha512=False):
    work = Path(output_dir)
    kernel = Kernel(input_path)
    data = bytearray(kernel.data)
    hook = lse_emul.locate(kernel)["hook"]

    def allocate(k, size):                  # 带 FP16 后 __TEXT_EXEC 尾部放不下：退到 prelink 代码区（b 可达 ±128MB）
        try:
            return allocate_hook(k, size)
        except ValueError:
            pass
        try:
            return allocate_prelink(k, size, near=hook, reach=1 << 27)
        except ValueError:                  # 再加上 CRC32/SHA3/DotProd 模拟后 prelink 空隙也不够：__hib_text 与 __text 之间的填充
            return allocate_section_padding(k, size)

    report = lse_emul.build(kernel, data, allocate, work, ext=True, fp16=True, sha512=sha512)
    out = work / "kc.lse.raw"
    out.write_bytes(data)
    report["output_kernel"] = str(out)
    return report
