"""沙盒按 macOS 的分工：macOS 由用户态 libsystem_secinit 读 seatbelt-profiles、从
/System/Library/Sandbox/Profiles 编译后经 SET_PROFILE 交给内核；iOS 内核反过来在 exec 时按名字套内置配置，
且删掉了 SET_PROFILE（syscall 0 直接 ENOTSUP）。结果 cfprefsd/dasd/bluetoothd 等 exec 被拒
（OS_REASON_EXEC 8），notifyd/logd 等 sandbox_init 失败，loginwindow 等不到 notifyd、WindowServer 不起。

- AMFI 取 seatbelt-profiles 名单：cbz（无此键）改成无条件，exec 时不套 iOS 内置配置
- Sandbox policy_syscall：call 0（SET_PROFILE）接受、不生效，返回 0（等同 macOS 关 SIP 的沙盒）
- 按名字的配置（sandbox_init SANDBOX_NAMED）：libsandbox 先用 call 22 问内核有没有这个内置配置，有就
  call 1 按名字应用，没有才找 Profiles/<名字>.sb。macOS 的 com.apple.opendirectoryd、sshd 的
  pure-computation 等是 macOS 内核内置、iOS 集合里没有，也没有 .sb 文件（opendirectoryd exit 71）。
  call 1、call 22 也一律返回 0
- exec 时 application-groups/system-groups 本地表里查不到，就经 host special port 25 向 containermanagerd
  要容器路径；macOS 的 containermanagerd 是 --system-container-mode=none、不注册这个端口，上行必败、
  exec 被拒（OS_REASON_EXEC 8：watchdogd/ReportCrash/awdd 的 systemgroup.com.apple.osanalytics）。
  不发上行，直接进"容器解析完成"
"""
import struct

from core.patch import Patch
from patches.lib.cave import allocate_prelink
from patches.lib.kernel import Kernel

AMFI_SITE, AMFI_NONE = 0xfffffff005ba7e5c, 0xfffffff005ba7ee4   # cbz x0, 无 seatbelt-profiles
DISPATCH = 0xfffffff0068ec46c                                     # b.hi 默认出口（call>0x1d 或 call==0）
EXIT = 0xfffffff0068ed808                                         # 返回 w23（默认 ENOTSUP）
TABLE, TABLE_BASE = 0xfffffff0068edfd0, 0xfffffff0068ec47c        # call 1..0x1d 跳转表（相对 TABLE_BASE）
NAMED = ((1, 0x10), (22, 0x7fc))                                  # (call, 原表项)：按名字应用、问内置配置
UPCALL, RESOLVED = 0xfffffff006903b9c, 0xfffffff006904410        # 要不要向 containermanagerd 上行；解析完成


def _b(pc, target):
    return 0x14000000 | (((target - pc) >> 2) & 0x3FFFFFF)


def _cond(pc, target, cond):
    if not -(1 << 20) <= target - pc < (1 << 20):
        raise ValueError(f"条件跳转超出 ±1MB：{pc:#x} → {target:#x}")
    return 0x54000000 | ((((target - pc) >> 2) & 0x7FFFF) << 5) | cond


class SandboxMacos(Patch):
    id = "kc.sandbox_macos"
    layer = "kc"
    feature = "macos"
    requires = ("kc.j81_clean",)
    note = "沙盒按 macOS 分工：exec 不套 seatbelt-profiles；SET_PROFILE/按名字的配置接受不生效"

    def apply(self, ctx, art):
        kernel = Kernel(art)
        data = bytearray(kernel.data)
        cave = allocate_prelink(kernel, 12, near=DISPATCH, reach=(1 << 20) - 0x4000)  # b.hi/cbnz 只能跳 ±1MB
        stub = [
            0x35000001 | (_cond(cave, EXIT, 0) & 0xFFFFE0),          # cbnz w1, EXIT
            0x52800017,                                              # mov w23, #0
            _b(cave + 8, EXIT),                                      # b EXIT
        ]
        sites = (
            (AMFI_SITE, 0xB4000440, _b(AMFI_SITE, AMFI_NONE)),
            (DISPATCH, _cond(DISPATCH, EXIT, 8), _cond(DISPATCH, cave, 8)),   # b.hi
            (UPCALL, 0x394283E8, _b(UPCALL, RESOLVED)),              # ldrb w8, [sp, #0xa0] → b
        )
        for va, old, new in sites:
            off = kernel.offset(va, 4)
            if struct.unpack_from("<I", data, off)[0] != old:
                raise ValueError(f"沙盒补丁点变化 {va:#x}")
            struct.pack_into("<I", data, off, new)
        for call, old in NAMED:                                      # 表项指到 cave+4：mov w23, #0; b EXIT
            off = kernel.offset(TABLE + 4 * (call - 1), 4)
            if struct.unpack_from("<i", data, off)[0] != old:
                raise ValueError(f"沙盒 call {call} 表项变化")
            struct.pack_into("<i", data, off, cave + 4 - TABLE_BASE)
        off = kernel.offset(cave, 12)
        data[off:off + 12] = struct.pack("<3I", *stub)
        out = ctx.wk("kc.sandbox-macos.raw")
        with open(out, "wb") as f:
            f.write(data)
        return out
