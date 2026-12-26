"""新系统接原机 12 版 SEP 固件：固定端点登记、SKS 初始化、邮箱中断唤醒、凭据与 SSE 通道（14/15/16 共用）。

12 的 SEP 不走新式 discovery，也不认新式请求号和 0x4000 缓冲。sep_endpoint.S 直接登记固定端点和
sep-endpoint,<名字> 服务；凭据管理改回请求 1、0x1000 缓冲。各版本的地址都在 LAYOUTS。
"""
from dataclasses import dataclass
from pathlib import Path

from core.assembly import assemble_labels
from patches.lib.kernel.cave import allocate_prelink
from patches.lib.epitaxy import isa

SOURCE = Path(__file__).with_name("sep_endpoint.S")
FIVE_SERVICES, SIX_SERVICES = 0x9100f295, 0x91012295        # add x21, x20, #5*12 / #6*12
REQUEST_4, REQUEST_1 = 0x52800081, 0x52800021               # mov w1, #4 / #1
SIZE_4000, SIZE_1000 = 0x52880002, 0x52820002               # mov w2, #0x4000 / #0x1000

VTABLE = dict(MANAGER_ENDPOINT=0x550, MANAGER_ALLOCATE=0x558, MANAGER_REGISTER=0x490, SKS_WORKLOOP=0x378,
              WORKLOOP_ADD=0xa0, ENDPOINT_START=0xb0, ENDPOINT_INPUT=0x100, ENDPOINT_OUTPUT=0x108,
              MANAGER_TRANSPORT=0x88, MAILBOX_STATUS=0x1008, MAILBOX_SEND=0x1010)


@dataclass(frozen=True)
class Layout:
    fields: dict                # sep_endpoint.S 用的对象字段偏移
    sks_init: int               # AppleSEPKeyStore 的端点初始化，整个换掉
    sks_callback: int
    calls: dict                 # sep_endpoint.S 里的 bl → 目标
    log: int
    wake: int                   # AppleSEPManager 的三处 hook（原指令在 HOOKS）
    irq: int
    services: int
    words: tuple                # 凭据 / SSE / 密钥：(地址, 原内容, 新内容)
    aks_tail: bool = False   # 14：代码放 AppleSEPKeyStore 执行段尾后面


HOOKS = dict(sks_init=0xd103c3ff, sep_legacy_wake=0xd10103ff, sep_legacy_irq=0xaa0003f3, sep_legacy_services=0xf90003f7)

LAYOUTS = {
    "ios14": Layout(
        dict(SKS_INPUT=0x138, SKS_OUTPUT=0x140, SKS_ENDPOINT=0x148, SKS_REPLY=0x150, MANAGER_STATE=0xcc,
             MANAGER_WAKE=0x168, MANAGER_PAGE_SIZE=0x17c, TRANSPORT_MMIO=0xa8),
        sks_init=0xfffffff0066f1110, sks_callback=0xfffffff0066f14dc,
        calls=dict(sks_enabled=0xfffffff0066f0ed0, sks_manager=0xfffffff0066f1008, sks_protocol=0xfffffff0066f1618,
                   sks_input_alloc_failed=0xfffffff006714070, sks_input_bind_failed=0xfffffff0067140b0,
                   sks_output_alloc_failed=0xfffffff006714084, sks_output_bind_failed=0xfffffff006714098,
                   sep_assert_wait=0xfffffff006444c08, sep_thread_block=0xfffffff006444ec0,
                   sep_thread_wakeup=0xfffffff006444f08, sep_service_factory=0xfffffff0064161e8),
        log=0xfffffff006444860,
        wake=0xfffffff00642ec60, irq=0xfffffff00642d048, services=0xfffffff00642cc14,
        words=((0xfffffff0069a42a8, REQUEST_4, REQUEST_1),          # 凭据请求号
               (0xfffffff0069a617c, SIZE_4000, SIZE_1000),          # 凭据收 / 发缓冲
               (0xfffffff0069a61d4, SIZE_4000, SIZE_1000),
               (0xfffffff006449aa0, SIZE_4000, SIZE_1000),          # SSE 收 / 发缓冲
               (0xfffffff006449af8, SIZE_4000, SIZE_1000)),
        aks_tail=True),
    "ios15": Layout(
        dict(SKS_INPUT=0x140, SKS_OUTPUT=0x148, SKS_ENDPOINT=0x150, SKS_REPLY=0x158, MANAGER_STATE=0xcc,
             MANAGER_WAKE=0x168, MANAGER_PAGE_SIZE=0x17c, TRANSPORT_MMIO=0x100),
        sks_init=0xfffffff0065eecfc, sks_callback=0xfffffff0065ef0d8,
        calls=dict(sks_enabled=0xfffffff0065eead4, sks_manager=0xfffffff0065eebf4, sks_protocol=0xfffffff0065ef214,
                   sks_input_alloc_failed=0xfffffff006612588, sks_input_bind_failed=0xfffffff006612604,
                   sks_output_alloc_failed=0xfffffff0066125b0, sks_output_bind_failed=0xfffffff0066125d8,
                   sep_assert_wait=0xfffffff00633bb2c, sep_thread_block=0xfffffff00633bde4,
                   sep_thread_wakeup=0xfffffff00633be2c, sep_service_factory=0xfffffff006308224),
        log=0xfffffff00633b76c,
        wake=0xfffffff006322630, irq=0xfffffff006320934, services=0xfffffff006320468,
        words=((0xfffffff0068f2388, REQUEST_4, REQUEST_1),
               (0xfffffff0068f445c, SIZE_4000, SIZE_1000),
               (0xfffffff0068f44b4, SIZE_4000, SIZE_1000),
               (0xfffffff006340d4c, SIZE_4000, SIZE_1000),
               (0xfffffff006340da4, SIZE_4000, SIZE_1000))),
    # tvOS 没有 AppleSSE，端点 12 登记了也没有客户端
    "ios16": Layout(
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
               (0xfffffff006aef06c, SIZE_4000, SIZE_1000))),
    # tvOS 17.6.1：凭据初始化后的那条请求号已经写死 1，只改两处缓冲大小
    "ios17": Layout(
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
               (0xfffffff006a8bc6c, SIZE_4000, SIZE_1000))),
}


def install_endpoints(ed, version, work):
    """装端点桥并改凭据/SSE；返回 sep_service_count 的地址（publish_sbio 用）。"""
    layout = LAYOUTS[version]
    code, labels = assemble_labels(SOURCE, work, {**VTABLE, **layout.fields})
    if layout.aks_tail:
        text = next(s for s in ed.kernel.ksegments("com.apple.driver.AppleSEPKeyStore") if s["name"] == "__TEXT_EXEC")
        base = (text["vm"] + text["fs"] + 15) & ~15
        if any(base < hi and lo < base + len(code) for lo, hi, _ in ed.kernel.claims()):
            raise ValueError("SKS 初始化代码超出 AKS 执行段后的空闲区")
    else:
        base = allocate_prelink(ed.kernel, len(code))
    for name, target in layout.calls.items():
        isa.fix(code, labels, name, base, target)
    isa.fix(code, labels, "sep_irq_resume", base, layout.irq + 4, isa.b)
    isa.fix(code, labels, "sep_services_resume", base, layout.services + 4, isa.b)
    isa.fix(code, labels, "sep_stage_log", base, layout.log, isa.b)
    at = labels["sks_callback"]
    code[at:at + 8] = isa.address(base + at, layout.sks_callback, 8)
    ed.place(base, code)
    for name, address in dict(sks_init=layout.sks_init, sep_legacy_wake=layout.wake, sep_legacy_irq=layout.irq,
                              sep_legacy_services=layout.services).items():
        ed.write(address, HOOKS[name], isa.b(address, base + labels[name]))
    for address, before, after in layout.words:
        ed.write(address, before, after)
    return base + labels["sep_service_count"]


def publish_sbio(ed, service_count):
    """Touch ID：服务表多登记末尾的 sbio。"""
    ed.write(service_count, FIVE_SERVICES, SIX_SERVICES)
