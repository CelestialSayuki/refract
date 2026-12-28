"""tvOS 16.6：原机 12 SEP 的端点登记与凭据通道（SKS 请求与 Data 密钥见 sks_rpc、sks_data）。"""
from patches.shared.kc.sep import install_endpoints
from patches.lib.kernel.step import KernelStep


class LegacySep(KernelStep):
    id = "kc.legacy_sep"
    note = "12 SEP 端点与凭据通道"

    def edit(self, ctx, ed):
        return dict(service_count=hex(install_endpoints(ed, "ios16", ctx.wk("legacy_sep"))))
