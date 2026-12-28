"""AppleSEPARTStorage 等 artr 端点不再 15 秒超时 panic。

N56 的 SEP 固件要等用户态 init_data_protection（seputil load）加载，manager 状态在那之前停在 2，
ARTRequestsService 登记不了；ARTStorage::withEndpoint 只等 15000ms，挂根、跑完前面的启动任务
很可能超过 15 秒，于是 REQUIRE(nullptr != as) panic（第 1~9 轮实测的就是这个）。
把 withEndpoint 里的 15000（mov w1,#0x3a98）改成 0x3a98<<16 ms，等价于一直等。
"""
from patches.lib.kernel.step import KernelStep

SITE = 0xfffffff006665234          # AppleSEPARTStorage::withEndpoint: mov w1, #0x3a98
OLD, NEW = 0x52875301, 0x52a75301  # mov w1,#15000 -> movz w1,#0x3a98,lsl #16


class ArtWait(KernelStep):
    id = "kc.art_wait"
    note = "ARTStorage 等 SEP 加载不超时"

    def edit(self, ctx, ed):
        ed.write(SITE, OLD, NEW)
