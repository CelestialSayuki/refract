"""15.8.8 Touch ID：Mesa 的 transact / IOMD / sendMessage 改走 12 的邮箱收发（引擎在 legacy_sep.install_transfer）。

不替换共用的 GenericTransfer.transact，只改 Mesa 自己的导入桩；收包入口按端点分派，非 SBIO 执行原生代码。
"""
from pathlib import Path

from core.patch import Patch
from patches.shared.impl.kc.sep import publish_sbio
from patches.lib.kernel.image import Editor, Kernel, write_output
from core.assembly import assemble_labels
from patches.device.t7000.impl.kc.mesa_bridge import patch_cookies
from patches.lib.kernel.cave import allocate_nearest
from patches.lib.epitaxy import isa
from patches.lib.kernel.macho_object import A8, compile_payload

HERE = Path(__file__).parent
RECEIVE = 0xfffffff006888dbc                    # GenericTransfer 收包：sub sp, sp, #0x80
TRANSACT_IMPORT = 0xfffffff0068b2e00
IMPORTS = {TRANSACT_IMPORT: "mesa_transact", 0xfffffff0068b2de8: "mesa_transact_iomd",
           0xfffffff0068b2ddc: "mesa_send_message"}
STUB = 0xb0003630                               # 三个导入桩的第一条都是同一条 adrp x16
CALLS = dict(mesa_get_endpoint=0xfffffff006888b50, mesa_lock=0xfffffff00688a1fc, mesa_unlock=0xfffffff00688a2d0,
             mesa_wait=0xfffffff00688a5cc, mesa_wake=0xfffffff00688a640, mesa_alloc=0xfffffff0076d66c8,
             mesa_free=0xfffffff0076d671c, mesa_copy=0xfffffff007128890, mesa_zero=0xfffffff007128ac0,
             mesa_log=0xfffffff0076d6958)
COOKIE_CALLS = (0xfffffff0068aa458, 0xfffffff0068aa48c, 0xfffffff0068aa4e4, 0xfffffff0068aa560,
                0xfffffff0068aa5a8, 0xfffffff0068aa638, 0xfffffff0068aa6e8, 0xfffffff0068aa7b4,
                0xfffffff0068aa7fc, 0xfffffff0068aa84c, 0xfffffff0068aa8c8, 0xfffffff0068aa908)
COOKIE_QUERY = 0xfffffff0068aa638


def install(ed, work, exports):
    payload = compile_payload(HERE / "mesa_transport.c", work, A8)
    dispatch, labels = assemble_labels(HERE / "mesa_dispatch.S", work)
    start = payload.size + 15 & ~15
    base = allocate_nearest(ed.kernel, start + len(dispatch), TRANSACT_IMPORT)
    code, entries = payload.link(base, CALLS | dict(
        mesa_gt_transact_wire=int(exports["sep_transfer_transact_wire"], 16),
        mesa_gt_receive_dispatch=int(exports["sep_transfer_receive_dispatch"], 16)))
    isa.fix(dispatch, labels, "mesa_receive_call", base + start, base + entries["mesa_receive"], isa.b)
    isa.fix(dispatch, labels, "mesa_receive_resume", base + start, RECEIVE + 4, isa.b)
    ed.place(base, code.ljust(start, b"\0") + dispatch)
    for address, name in IMPORTS.items():
        ed.write(address, STUB, isa.b(address, base + entries[name]))
    ed.write(RECEIVE, 0xd10203ff, isa.b(RECEIVE, base + start + labels["mesa_receive_dispatch"]))
    patch_cookies(ed, COOKIE_CALLS, COOKIE_QUERY)


class TouchId(Patch):
    id = 'kc.touchid'
    layer = 'kc'
    feature = 'core'
    scope = 'version'
    requires = ('kc.legacy_sep',)
    after = ('kc.rtbuddy_legacy',)
    note = 'Touch ID：SBIO=8、Mesa native12 收发转换；非活动/默认域 v2 与 token 撤销已转换；具名/非默认域仍拒绝，非设备可用声明'

    def apply(self, ctx, art):
        legacy, work, ed = ctx.patch_reports['kc.legacy_sep'], ctx.wk('touchid'), Editor(Kernel(art))
        publish_sbio(ed, int(legacy['service_count'], 16))
        install(ed, work, legacy['exports'])
        ctx.patch_reports[self.id] = dict(caves=ed.caves)
        return write_output(work, 'kc.touchid.raw', ed.data)
