"""把 iOS 14 内核裁掉的审计会话编回去：会话表、会话端口、posix_spawn 的 PSPA_AU_SESSION、/dev/auditsessions。

launchd、WindowServer、loginwindow 都按凭据里的会话（和内核盖在消息上的 audit token）认人；全系统假装一个会话时
launchd 能开机，但 loginwindow 建不了图形会话，立刻退出。
会话本体与 macos12 共用 audit_session.c。顺带：放开 SIP 检查的 csrctl（与移植 kext 的 csr_check 桩一致）、identitysvc。
挂钩点与内部函数由设备层 kc_sites 的 SESSION 给出。
"""
import struct
from pathlib import Path

from core.patch import Patch
from patches.lib.epitaxy import isa
from patches.lib.kernel import kcc
from patches.lib.kernel.cave import allocate_prelink
from patches.lib.kernel.image import Kernel
from patches.system.macos12.kc.syscalls import ENTRY, NOP, sysent
from patches.system.macos12.kc.xnu.build import data_slack
from patches.system.macos12.kc import _sites

HERE = Path(__file__).parent
XNU = Path(__file__).parents[2] / "macos12/kc/xnu"
SOURCES = [XNU / "audit_session.c", XNU / "csr.c", HERE / "session_host.c", HERE / "identitysvc.c", HERE / "session_hooks.S"]
RET = 0xd65f03c0
# 系统调用号: (函数, 参数个数, 参数字节数)
CALLS = {351: ("refract_audit_auditon", 3, 12), 353: ("refract_audit_getauid", 1, 4), 354: ("refract_audit_setauid", 1, 4),
         357: ("refract_audit_getaudit_addr", 2, 8), 358: ("refract_audit_setaudit_addr", 2, 8),
         428: ("refract_audit_session_self", 0, 0), 429: ("refract_audit_session_join", 1, 4),
         432: ("refract_audit_session_port", 2, 8), 483: ("refract_csrctl", 3, 12), 293: ("refract_identitysvc", 2, 8)}


class AuditSessions(Patch):
    id = "kc.audit_sessions"
    layer = "kc"
    feature = "macos"
    after = ("kc.kextport", "kc.iosurface", "kc.syscalls")
    note = "审计会话（launchd 开机与图形登录必需）+ csrctl、identitysvc"

    def apply(self, ctx, art):
        kernel, site = Kernel(art), _sites.load(ctx, "SESSION")
        words = lambda va, n: struct.unpack(f"<{n}I", kernel.read(va, 4 * n))
        for name, (va, old) in {**site["hooks"], **site["code"]}.items():
            if words(va, len(old)) != old:
                raise ValueError(f"审计会话：{name} @ {va:#x} 原指令不符")

        symbols = {k.lstrip("_"): v for k, v in kernel.symbols().items()} | site["symbols"]
        objs = kcc.compile_sources(SOURCES, ctx.wk("audit_sessions"), defines={"REFRACT_AUDIT_ONLY": None, **site["defines"]})
        data_base, room = data_slack(kernel)
        symbols |= dict(refract_data_start=data_base, refract_data_end=data_base)
        code, data_size, _ = kcc.link(objs, 0xfffffff000000000, data_base, symbols)
        if data_size > room:
            raise ValueError(f"可写状态 {data_size:#x} 字节放不进 __DATA 段尾（{room:#x}）")
        symbols["refract_data_end"] = data_base + data_size
        base = allocate_prelink(kernel, len(code))
        code, _, labels = kcc.link(objs, base, data_base, symbols)
        labels = {k.lstrip("_"): v for k, v in labels.items()}

        def put(label, word):
            at = labels[label] - base
            if struct.unpack_from("<I", code, at)[0] != NOP:
                raise ValueError(f"占位 {label} 不是 NOP")
            struct.pack_into("<I", code, at, word)

        data = bytearray(kernel.data)
        for name, (va, old) in site["hooks"].items():
            if len(old) == 1:                                   # 一条的在跳板里重放
                put(f"hk_{name}_orig", old[0])
            back = f"hk_{name}_back"
            put(back, isa.b(labels[back], va + 4 * len(old)))
            struct.pack_into("<I", data, kernel.offset(va, 4), isa.b(va, labels[f"hk_{name}"]))
        for label, va in site["exits"].items():
            put(label, isa.b(labels[label], va))

        # 端口动作第一遍预校验：类型 2 原本是 EINVAL，改成和 SPECIAL(0) 一样"继续下一项"
        table = kernel.offset(site["spawn_precheck"][0], 14)
        entries = struct.unpack_from("<7H", data, table)
        if entries != site["spawn_precheck"][1]:
            raise ValueError("posix_spawn 端口动作预校验表不符")
        struct.pack_into("<H", data, table + 2 * 2, entries[0])

        table, call = sysent(kernel)
        for nr, (name, narg, size) in CALLS.items():
            # mov w0, #err; ret，或者 nosys（sysent[0]）
            if call(nr) != call(0) and words(call(nr), 2)[1] != RET:
                raise ValueError(f"系统调用 {nr} 不是空桩")
            at = kernel.offset(table + nr * ENTRY, ENTRY)
            struct.pack_into("<Q", data, at, labels[name])
            struct.pack_into("<hH", data, at + 20, narg, size)
        off = kernel.offset(base, len(code))
        data[off:off + len(code)] = code
        out = Path(ctx.wk("audit_sessions")) / "kc.audit_sessions.raw"
        out.write_bytes(data)
        return str(out)
