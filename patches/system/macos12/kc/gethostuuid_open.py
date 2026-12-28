"""gethostuuid 不做沙盒 hw.uuid 检查（同 macOS），apsd 等后台服务才能拿到主机 UUID。"""
from patches.lib.kernel.step import KernelStep
from patches.system.macos12.kc import _sites

OLD = 0x34000180                     # cbz w0, ...（mac_system_check_info "hw.uuid"）
NEW = 0xD503201F                     # nop


class GethostuuidOpen(KernelStep):
    id = "kc.gethostuuid_open"
    feature = "macos"
    note = "gethostuuid 不做沙盒 hw.uuid 检查（同 macOS），apsd 拿得到主机 UUID"

    def edit(self, ctx, ed):
        site = _sites.load(ctx, "GETHOSTUUID_OPEN")
        ed.write(site, OLD, NEW)
