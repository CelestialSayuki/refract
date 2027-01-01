"""ARTStorage 等 SEP 加载不超时，原因见 system/ios16/kc/art_wait.py。"""
from patches.lib.kernel.step import KernelStep

SITE = 0xfffffff0065d4d08          # AppleSEPARTStorage::withEndpoint: mov w1, #15000
OLD, NEW = 0x52875301, 0x52a75301  # → #0x3a98, lsl #16


class ArtWait(KernelStep):
    id = "kc.art_wait"
    note = "ARTStorage 等 SEP 加载不超时"

    def edit(self, ctx, ed):
        ed.write(SITE, OLD, NEW)
