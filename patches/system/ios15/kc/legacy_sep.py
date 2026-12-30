"""15.8.8 特有的 SEP 改动：SKS 请求转 v0、APFS 旧式媒体密钥、ART/ACM 报文体，以及 Touch ID 用的旧式收发引擎。

ART 和 SCRD 走 AppleSEPManager 端点，不走 GenericTransfer；收发引擎只接带 bit31 标记的 SBIO 描述符，
其余 GenericTransfer 流量保持原生。
"""
import hashlib
from pathlib import Path
import struct

from patches.shared.kc.sep import REQUEST_1, REQUEST_4, SIZE_1000, SIZE_4000, Layout, install_endpoints
from patches.lib.kernel.step import KernelStep
from core.assembly import assemble_labels
from patches.lib.kernel.cave import allocate_prelink
from patches.lib.epitaxy import isa
from patches.lib.kernel.macho_object import A8, compile_payload

HERE = Path(__file__).parent
ENDPOINTS = Layout(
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
           (0xfffffff006340da4, SIZE_4000, SIZE_1000)))

# ------------------------------------------------------------------ SKS 请求 → 内核保留的 v0 编码器

V0 = dict(media_create=0xfffffff0065fe4ac, media_unwrap=0xfffffff0065fe96c, file_op=0xfffffff0065f966c,
          file_wrap=0xfffffff0065fa2ec, file_unwrap=0xfffffff0065fa8d8, sks61=0xfffffff0065ffa6c,
          backup_rewrap=0xfffffff0065fc8d0)
# 新式编码器：(入口, 原第一条 sub sp)
RPC = dict(media_create_v1=(0xfffffff0065fe704, 0xd10403ff), media_unwrap_v1=(0xfffffff0065feb60, 0xd10443ff),
           file_op_v1=(0xfffffff0065f9898, 0xd105c3ff), file_wrap_v1=(0xfffffff0065fa4bc, 0xd105c3ff),
           file_unwrap_v1=(0xfffffff0065fab9c, 0xd10643ff), file_op_v2=(0xfffffff0065f9ac8, 0xd10603ff),
           file_wrap_v2=(0xfffffff0065fa6a8, 0xd10603ff), file_unwrap_v2=(0xfffffff0065fae6c, 0xd10683ff))
SKS61 = dict(sks61_v1=(0xfffffff0065ffbd0, 0xd10383ff))
BACKUP = dict(backup_rewrap_v1=(0xfffffff0065fca68, 0xd104c3ff))


def _encoders(ed, work, source, encoders, encode=isa.bl):
    """装一份 .S：它的 call_<名字> 调 v0，新式编码器入口跳到它的 <名字>。"""
    code, labels = assemble_labels(HERE / source, work)
    base = allocate_prelink(ed.kernel, len(code))
    for name in encoders:
        isa.fix(code, labels, "call_" + name, base, V0[name.rsplit("_", 1)[0]], encode)
    ed.place(base, code)
    for name, (address, original) in encoders.items():
        ed.write(address, original, isa.b(address, base + labels[name]))


def install_rpc(ed, work):
    """媒体/文件密钥（SKS 9/15/16/49/50）。"""
    _encoders(ed, work, "sep_rpc.S", RPC)


def install_optional_rpc(ed, work):
    """SKS61（空 cookie 才转 v0）与 SKS31（iCloud 备份重包密钥，v1 被 N56 SEP 回 -13）。"""
    _encoders(ed, work, "sep_sks61.S", SKS61, isa.b)
    _encoders(ed, work, "sep_backup.S", BACKUP)


# ------------------------------------------------------------------ APFS / SKS 的旧式媒体密钥

MOV_W0_1, MOV_W0_0 = 0x52800020, 0x52800000
CONTROLS = (
    (0xfffffff00673b988, "6ce10194", MOV_W0_1),             # 新建媒体密钥记录：tag 1
    (0xfffffff00673ba50, "3ae10194", MOV_W0_1),             # 分发走旧回调 +0x28
    (0xfffffff0067ef040, "be13ff97", MOV_W0_1),             # 包装记录：tag 2
    (0xfffffff0067ef394, "ff4302d1", MOV_W0_0),             # class M 迁移函数直接返回 0，锁和引用由调用方释放
    (0xfffffff0067ef398, "fc6f03a9", isa.RET),
    (0xfffffff0068e0d64, "ffc300d1", MOV_W0_0),             # 没有 locker
    (0xfffffff0068e0d68, "f44f01a9", isa.RET),
    (0xfffffff0065ed00c, "40090054", isa.b(0xfffffff0065ed00c, 0xfffffff0065ed134)),    # 不取 volume cookie
    (0xfffffff0065fb8bc, "28008052", 0x52800008),                  # 加载临时解锁凭据：版本 1 → 0，升级时靠它保持解锁
)


def install_controls(ed):
    for address, before, after in CONTROLS:
        ed.write(address, bytes.fromhex(before), after)


# ------------------------------------------------------------------ 旧式收发引擎与 ART/ACM 报文体

RAW_SEND, GET_ENDPOINT, TRANSACT = 0xfffffff006888f84, 0xfffffff006888b50, 0xfffffff006889160
SUB_70, SUB_A0 = 0xd101c3ff, 0xd10283ff
RECORD_LENGTH = 0xfffffff00632efe8
RUNTIME_CALLS = dict(sep_transfer_get_endpoint=GET_ENDPOINT, sep_transfer_lock=0xfffffff00688a1fc,
                     sep_transfer_unlock=0xfffffff00688a2d0, sep_transfer_wait=0xfffffff00688a5cc,
                     sep_transfer_wake=0xfffffff00688a640, sep_transfer_alloc=0xfffffff0076d66c8,
                     sep_transfer_free=0xfffffff0076d671c, sep_transfer_copy=0xfffffff007128890,
                     sep_transfer_zero=0xfffffff007128ac0)
ACM_BUILDER, XART_RECEIVER = 0xfffffff0068f5a84, 0xfffffff00631e7fc
# 原生调用链上的接入点：(地址, 原指令, 编码, 目标：导出名或原生地址)
LIVE_HOOKS = (
    (ACM_BUILDER, "ff4302d1", isa.b, "sep_transfer_acm_build_live"),
    (0xfffffff0063262b0, "a0560094", isa.bl, "sep_transfer_art_manifest_copy_live"),
    (0xfffffff0063263c0, "5c560094", isa.bl, "sep_transfer_art_load_copy_live"),
    (0xfffffff006326ac8, "48210094", isa.bl, "sep_transfer_art_persist_length_live"),
    (XART_RECEIVER, "ff4303d1", isa.b, "sep_transfer_xart_receive_live"),
    (0xfffffff0068f60bc, "170b0034", isa.b, 0xfffffff0068f621c),        # ACM external form 走 cmd18
    (0xfffffff0068f5d48, "77090034", isa.b, 0xfffffff0068f5e74),        # ACM context 走 cmd1 / 17 字节应答
)


def _manifest(magic, version, size, c_offset, c_size, *sources):
    """载荷自带的 64 字节标记：魔数、版本、大小和源文件摘要。"""
    digest = hashlib.sha256(" ".join(A8).encode() + b"\0" + b"".join((HERE / n).read_bytes() for n in sources)).digest()
    return struct.pack("<16sIIII32s", magic, version, size, c_offset, c_size, digest)


def install_transfer(ed, work):
    """返回收发引擎的导出（mesa_bridge 用）。"""
    code, labels = assemble_labels(HERE / "sep_transfer.S", work)
    base = allocate_prelink(ed.kernel, len(code))
    isa.fix(code, labels, "sep_transfer_native_resume", base, RAW_SEND + 4, isa.b)
    isa.fix(code, labels, "sep_transfer_get_endpoint", base, GET_ENDPOINT)
    ed.place(base, code)
    ed.write(RAW_SEND, SUB_70, isa.b(RAW_SEND, base))

    # 收发引擎：入口分派 + C + 标记
    payload = compile_payload(HERE / "sep_transfer_runtime.c", work, A8)
    dispatch, labels = assemble_labels(HERE / "sep_transfer_dispatch.S", work)
    start = len(dispatch) + 15 & ~15
    size = start + payload.size + 64
    base = allocate_prelink(ed.kernel, size)
    code, runtime = payload.link(base + start, RUNTIME_CALLS)
    runtime = {name: base + start + at for name, at in runtime.items()}
    isa.fix(dispatch, labels, "sep_transfer_runtime_jump", base, runtime["sep_transfer_transact_wire"], isa.b)
    isa.fix(dispatch, labels, "sep_transfer_transact_resume", base, TRANSACT + 4, isa.b)
    ed.place(base, dispatch.ljust(start, b"\0") + code + _manifest(
        b"REFSEP-XFER-V2", 2, size, start, len(code),
        "sep_transfer_runtime.c", "sep_transfer_runtime.h", "sep_transfer_dispatch.S"))
    ed.write(TRANSACT, SUB_A0, isa.b(TRANSACT, base))

    # ART / xART / ACM 报文体
    payload = compile_payload(HERE / "sep_transfer_bodies.c", work, A8)
    size = 64 + payload.size
    base = allocate_prelink(ed.kernel, size)
    code, bodies = payload.link(base + 64, dict(sep_transfer_art_native_record_length=RECORD_LENGTH))
    ed.place(base, _manifest(b"REFSEP-BODY-V2", 2, size, 64, len(code), "sep_transfer_bodies.c",
                             "sep_transfer_bodies.h", "sep_transfer_runtime.h") + code)
    bodies = {name: base + 64 + at for name, at in bodies.items()}

    # 把报文体接进原生调用链
    payload = compile_payload(HERE / "sep_transfer_live.c", work, A8)
    dispatch, labels = assemble_labels(HERE / "sep_transfer_live_dispatch.S", work)
    start = 64 + len(dispatch) + 15 & ~15
    size = start + payload.size
    base = allocate_prelink(ed.kernel, size)
    resume = {name: base + 64 + labels[name] for name in ("sep_transfer_acm_native_build",
                                                          "sep_transfer_xart_native_receive")}
    code, live = payload.link(base + start, bodies | resume | dict(
        sep_transfer_live_native_copy=0xfffffff00633bd30, sep_transfer_art_native_record_length=RECORD_LENGTH))
    isa.fix(dispatch, labels, "sep_transfer_acm_build_resume", base + 64, ACM_BUILDER + 4, isa.b)
    isa.fix(dispatch, labels, "sep_transfer_xart_receive_resume", base + 64, XART_RECEIVER + 4, isa.b)
    ed.place(base, _manifest(b"REFSEP-LIVE-V1", 1, size, start, len(code), "sep_transfer_live.c",
                             "sep_transfer_live_dispatch.S", "sep_transfer_bodies.h", "sep_transfer_runtime.h")
             + dispatch.ljust(start - 64, b"\0") + code)
    for address, before, encode, target in LIVE_HOOKS:
        target = base + start + live[target] if isinstance(target, str) else target
        ed.write(address, bytes.fromhex(before), encode(address, target))
    return {name: hex(runtime[name]) for name in ("sep_transfer_transact_wire", "sep_transfer_receive_dispatch")}


class LegacySep(KernelStep):
    id = "kc.legacy_sep"
    note = "旧 SEP 协议、密钥与凭据管理兼容，Touch ID 用的旧式收发引擎"

    def edit(self, ctx, ed):
        work = ctx.wk("legacy_sep")
        install_rpc(ed, work)
        service_count = install_endpoints(ed, ENDPOINTS, work)
        install_controls(ed)
        exports = install_transfer(ed, work)
        install_optional_rpc(ed, work)
        return dict(service_count=hex(service_count), exports=exports)
