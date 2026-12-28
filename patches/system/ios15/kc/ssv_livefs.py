"""封存过的系统卷找不到根快照时改挂 livefs，不改快照和封存元数据。

原版 APFS 在 sealed 卷上找不到要求的根快照时 panic（"Failed to find the root snapshot ...
Rooting from the live fs of a sealed volume is not allowed on a RELEASE build"）。把这条
tbnz w8,#5（bit5 = sealed）改成 nop，走它本来就有的 livefs 挂载路径。上游 PongoOS 的
root_livefs 在 #if 0 里；rootvp 认证由 kc.palera1n 处理。
"""
from patches.lib.kernel.step import KernelStep

APFS = "com.apple.filesystems.apfs"
SITE = 0x6E150                                  # APFS __TEXT_EXEC 内偏移
OLD, NEW = 0x37280108, 0xd503201f               # tbnz w8, #5 → nop


class SsvLivefs(KernelStep):
    id = "kc.ssv_livefs"
    requires = ("kc.palera1n", "kc.boot_volumes")
    note = "封存卷找不到根快照时挂 livefs"

    def edit(self, ctx, ed):
        text = next(s for s in ed.kernel.ksegments(APFS) if s["name"] == "__TEXT_EXEC")
        ed.write(text["vm"] + SITE, OLD, NEW)
