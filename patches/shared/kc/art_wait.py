"""AppleSEPARTStorage 等 artr 端点不再 15 秒超时 panic：做法，位置由各系统给。

旧 SEP 固件要等用户态（seputil load）加载，之前登记不了 artr 端点；withEndpoint 只等 15000 ms，挂根、跑完前面的启动任务
可能超过它，于是 REQUIRE(nullptr != as) panic。把 15000（mov w1, #0x3a98）改成 0x3a98<<16 毫秒（约 11 天），等价于一直等。
"""
from patches.lib.kernel.step import KernelStep

OLD, NEW = 0x52875301, 0x52a75301  # mov w1, #15000 → movz w1, #0x3a98, lsl #16


class ArtWait(KernelStep):
    note = "ARTStorage 等 SEP 加载不超时"
    site = None                     # AppleSEPARTStorage::withEndpoint 里的 mov w1, #0x3a98

    def edit(self, ctx, ed):
        ed.write(self.site, OLD, NEW)
