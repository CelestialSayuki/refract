"""新系统接原机 12 版 SEP 固件：固定端点登记、SKS 初始化、邮箱中断唤醒、凭据与 SSE 通道。

12 的 SEP 不走新式 discovery，也不认新式请求号和 0x4000 缓冲。sep_endpoint.S 直接登记固定端点和
sep-endpoint,<名字> 服务；凭据管理改回请求 1、0x1000 缓冲。各系统的地址写在 system/<系统>/kc/legacy_sep.py 的 ENDPOINTS。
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


def install_endpoints(ed, layout, work):
    """装端点桥并改凭据/SSE；返回 sep_service_count 的地址（publish_sbio 用）。"""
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
