"""tvOS 16.6：原机 12 SEP 的端点登记与凭据通道（SKS 请求与 Data 密钥见 sks_rpc、sks_data）。"""
from patches.shared.kc.sep import REQUEST_1, SIZE_1000, SIZE_4000, Layout, install_endpoints
from patches.lib.kernel.step import KernelStep

# tvOS 没有 AppleSSE，端点 12 登记了也没有客户端
ENDPOINTS = Layout(
    dict(SKS_INPUT=0x148, SKS_OUTPUT=0x150, SKS_ENDPOINT=0x158, SKS_REPLY=0x160, MANAGER_STATE=0xd4,
         MANAGER_WAKE=0x170, MANAGER_PAGE_SIZE=0x184, TRANSPORT_MMIO=0x100, SERVICES_LOG=1),
    sks_init=0xfffffff00668a0a4, sks_callback=0xfffffff00668a480,
    calls=dict(sks_enabled=0xfffffff006689e7c, sks_manager=0xfffffff006689f9c, sks_protocol=0xfffffff00668a644,
               sks_input_bind_failed=0xfffffff0066ad048, sks_output_bind_failed=0xfffffff0066ad01c,
               sep_assert_wait=0xfffffff00667b8d0, sep_thread_block=0xfffffff00667bb94,
               sep_thread_wakeup=0xfffffff00667bbdc, sep_service_factory=0xfffffff006647224),
    log=0xfffffff00667b528,
    wake=0xfffffff006661a94, irq=0xfffffff00665fbe0, services=0xfffffff00665f6f0,
    words=((0xfffffff006aec9fc, 0x1a9f1501, REQUEST_1),         # csinc w1, w8, wzr, ne（3 或 1）
           (0xfffffff006aef014, SIZE_4000, SIZE_1000),
           (0xfffffff006aef06c, SIZE_4000, SIZE_1000)))


class LegacySep(KernelStep):
    id = "kc.legacy_sep"
    note = "12 SEP 端点与凭据通道"
    endpoints = ENDPOINTS

    def edit(self, ctx, ed):
        return dict(service_count=hex(install_endpoints(ed, self.endpoints, ctx.wk("legacy_sep"))))
