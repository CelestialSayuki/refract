"""17 内核里 SEP 服务的字段和函数位置，做法同 system/ios16/kc/legacy_sep.py。"""
from patches.shared.kc.sep import SIZE_1000, SIZE_4000, Layout
from patches.system.ios16.kc import legacy_sep

ENDPOINTS = Layout(
    dict(SKS_INPUT=0x138, SKS_OUTPUT=0x140, SKS_ENDPOINT=0x148, SKS_REPLY=0x150, MANAGER_STATE=0xcc,
         MANAGER_WAKE=0x180, MANAGER_PAGE_SIZE=0x194, TRANSPORT_MMIO=0x100, SERVICES_LOG=1),
    sks_init=0xfffffff0065fb194, sks_callback=0xfffffff0065fb570,
    calls=dict(sks_enabled=0xfffffff0065faf54, sks_manager=0xfffffff0065fb074, sks_protocol=0xfffffff0065fb67c,
               sks_input_bind_failed=0xfffffff006620594, sks_output_bind_failed=0xfffffff006620568,
               sep_assert_wait=0xfffffff0065ebbb8, sep_thread_block=0xfffffff0065ebe94,
               sep_thread_wakeup=0xfffffff0065ebedc, sep_service_factory=0xfffffff0065b5ef4),
    log=0xfffffff0065eb7e0,
    wake=0xfffffff0065d1074, irq=0xfffffff0065cf234, services=0xfffffff0065ced40,
    words=((0xfffffff006a8bc14, SIZE_4000, SIZE_1000),
           (0xfffffff006a8bc6c, SIZE_4000, SIZE_1000)))


class LegacySep(legacy_sep.LegacySep):
    id = "kc.legacy_sep"
    endpoints = ENDPOINTS
