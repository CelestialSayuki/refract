"""macOS 用户态（arm64e 改写后）剩下的 ARMv8.1+/8.2 指令交给内核陷入模拟。

LSE 原子、CAS、LDAPR 之外再加 CASP、RCPC2（LDAPUR/STLUR 族）、LDRAA/LDRAB（keysOff 下就是 LDR），
见 patches/lib/kernel/lse_emul.S 的 LSE_EXT；标量半精度（FEAT_FP16）见 patches/lib/kernel/fp16_emul.c。
cave 优先放 __TEXT_EXEC 末尾的零填充区，放不下就放 prelink 代码区。
"""
from patches.lib.kernel import lse_emul
from patches.lib.kernel.cave import allocate_hook, allocate_prelink, allocate_section_padding
from patches.lib.kernel.step import KernelStep


def _allocate(kernel, size, hook):
    """带 FP16 后 __TEXT_EXEC 尾部放不下：退到 prelink 代码区（b 可达 ±128MB），再不够就用 __hib_text 与 __text 之间的填充。"""
    try:
        return allocate_hook(kernel, size)
    except ValueError:
        pass
    try:
        return allocate_prelink(kernel, size, near=hook, reach=1 << 27)
    except ValueError:
        return allocate_section_padding(kernel, size)


class LseEmul(KernelStep):
    id = "kc.lse_emul"
    feature = "macos"
    note = "LSE/CAS/CASP/RCPC2/LDRAA/标量 FP16 陷入模拟"

    def edit(self, ctx, ed):
        hook = lse_emul.locate(ed.kernel)["hook"]
        return lse_emul.build(ed.kernel, ed.data, lambda k, size: _allocate(k, size, hook), ctx.wk("lse_emul"),
                              ext=True, fp16=True, sha512=bool(ctx.t.get("lse_sha512")))
