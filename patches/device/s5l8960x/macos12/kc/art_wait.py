"""AppleSEPARTStorage 等 artr 端点不再 15 秒超时 panic。

J85（A7）用 12.5.8 SEP 固件配 macOS 12.6 单卷时，launchd 挂载并启动 data-protection（seputil load）
需要超过 15 秒；AppleSEPARTStorage::withEndpoint 只等 15000 ms（mov w1, #0x3a98），超时返回 NULL
导致 AppleSEPARTStorageService::start 触发 REQUIRE(nullptr != as) panic。
把 15000 ms 改成 0x3a98<<16 ms（约 11 天），让它等到 SEP 完成启动并登记 artr 端点。
"""
from patches.lib.kernel.step import KernelStep

SITE = 0xfffffff006325e10          # AppleSEPARTStorage::withEndpoint: mov w1, #0x3a98 (bl 0xfffffff006320ff0 'artr')
OLD, NEW = 0x52875301, 0x52a75301  # mov w1, #15000 -> movz w1, #0x3a98, lsl #16


class ArtWait(KernelStep):
    id = "kc.art_wait"
    feature = "macos"
    note = "AppleSEPARTStorage 等 artr 端点超时 15s → 无限，避免 12.5.8 SEP 启动慢时 panic"

    def edit(self, ctx, ed):
        ed.write(SITE, OLD, NEW)
