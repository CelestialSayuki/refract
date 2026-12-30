"""14.8 特有的 SEP 改动：SKS 请求改走内核保留的 v0 编码器，APFS 用旧式媒体密钥。"""
from pathlib import Path

from patches.shared.kc.sep import REQUEST_1, REQUEST_4, SIZE_1000, SIZE_4000, Layout, install_endpoints
from patches.lib.kernel.step import KernelStep
from core.assembly import assemble_labels
from patches.lib.kernel.cave import allocate_hook
from patches.lib.epitaxy import isa

HERE = Path(__file__).parent
ENDPOINTS = Layout(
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
    aks_tail=True)
V0 = {
    "media_create": 0xfffffff0066fff2c,
    "media_unwrap": 0xfffffff0067003bc,
    "file_op": 0xfffffff0066fb8d0,
    "file_wrap": 0xfffffff0066fc48c,
    "file_unwrap": 0xfffffff0066fca28,
}
# 新式编码器：(入口, 原第一条 sub sp)
ENCODERS = {
    "media_create_v1": (0xfffffff00670016c, 0xd10403ff),
    "media_unwrap_v1": (0xfffffff006700598, 0xd10443ff),
    "file_op_v1": (0xfffffff0066fbae8, 0xd105c3ff),
    "file_wrap_v1": (0xfffffff0066fc63c, 0xd105c3ff),
    "file_unwrap_v1": (0xfffffff0066fccd8, 0xd10643ff),
    "file_op_v2": (0xfffffff0066fbcfc, 0xd10603ff),
    "file_wrap_v2": (0xfffffff0066fc810, 0xd10603ff),
    "file_unwrap_v2": (0xfffffff0066fcf90, 0xd10683ff),
}

MOV_W0_1 = 0x52800020
CONTROLS = (
    (0xfffffff006822ae4, "22000094", MOV_W0_1),                 # 新建媒体密钥记录：tag 1
    (0xfffffff006822c4c, "c8ffff97", MOV_W0_1),                 # 分发走旧回调
    (0xfffffff0068bd3dc, "e495fd97", MOV_W0_1),                 # 包装记录：tag 2
    (0xfffffff006836858, "685e40f9", 0x52800008),               # class M 迁移：直接到清理
    (0xfffffff00683685c, "088d42f9", isa.b(0xfffffff00683685c, 0xfffffff0068368d4)),
    (0xfffffff006995488, "ffc300d1", 0x52800000),               # 没有 locker
    (0xfffffff00699548c, "f44f01a9", isa.RET),
    (0xfffffff0066ef4c4, "a0080054", isa.b(0xfffffff0066ef4c4, 0xfffffff0066ef5d8)),    # 不取 volume cookie
    (0xfffffff0066fd934, "28008052", 0x52800008),                  # 加载临时解锁凭据：版本 1 → 0，升级时靠它保持解锁
)


def install_rpc(ed, work):
    code, labels = assemble_labels(HERE / "sep_rpc.S", work)
    base = allocate_hook(ed.kernel, len(code))
    for name in ENCODERS:
        operation, version = name.rsplit("_", 1)
        isa.fix(code, labels, f"{version}call_{operation}", base, V0[operation])
    ed.place(base, code)
    for name, (address, original) in ENCODERS.items():
        ed.write(address, original, isa.b(address, base + labels[name]))


def install_controls(ed):
    for address, before, after in CONTROLS:
        ed.write(address, bytes.fromhex(before), after)


class LegacySep(KernelStep):
    id = "kc.legacy_sep"
    after = ("kc.checkra1n",)
    note = "旧 SEP 协议、密钥与凭据管理兼容"

    def edit(self, ctx, ed):
        work = ctx.wk("legacy_sep")
        install_rpc(ed, work)
        install_controls(ed)
        return dict(service_count=hex(install_endpoints(ed, ENDPOINTS, work)))
