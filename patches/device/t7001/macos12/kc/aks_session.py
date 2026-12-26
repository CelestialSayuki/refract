"""AppleSEPKeyStore：macOS libaks 的会话钥匙包句柄（-3）按 macOS 语义解析到登录用户的钥匙包。

macOS libaks 的 session_keybag_handle 是 -3（调用者所在会话的用户钥匙包），macOS 内核按审计信息的
auid 解析成 -auid；auid 为 0/-1（系统守护进程）时落到设备包。iOS 内核把 -3 解释成"调用者 persona 的
会话"，只给教育版多用户用：macOS 进程没有 persona（取到 -1），securityd、biometrickitd 等的 AKS 调用
全部 "unexpected session ... uid: -1" 被拒（e00002c2）。

用户钥匙包由 macOS 原生 securityd_service 管：建账户时用登录密码建 ~/Library/Keychains/<UUID>/user.kb，
登录时 kb_load（aks_load_bag + aks_set_system(h, uid)，SEP 里登记会话 -uid）+ kb_unlock。实测 J81 的
sepOS 接受（kb_load/kb_unlock 均 success）。coreauthd（用户 agent）验登录密码、secd 的钥匙串走 -3，
所以 -3 必须落到 -uid：只落到设备包 0 时（无口令）验密 e00002ce，Touch ID 添加指纹"认证已取消"。

1. 建连接时 client+0xf0 存的是 asid（全 kext 只有日志读它），改存 auid；
2. 解析 -3 时不取 persona，改读 client+0xf0；
3. auid 不在 [3, 0x7ffffffe]（root 0、无会话 -1）时原本跳去报错，改成句柄取 0（设备包）：
   b.hi 报错 -> csneg w8, wzr, w22, hi；其后的 neg w8, w22 -> nop。
"""
import struct

from core.patch import Patch
from patches.lib.kernel.image import Kernel

SITES = (
    (0xfffffff0065f61a4, 0xB9402508, 0xB9400108),   # ldr w8, [x8, #0x24]（asid）-> ldr w8, [x8]（auid）
    (0xfffffff0065f65d8, 0x97FFBA8A, 0xB940F2A0),   # bl persona_id -> ldr w0, [x21, #0xf0]（建连接时存的 auid）
    (0xfffffff0065f65f0, 0x54000168, 0x5A9687E8),   # b.hi 报错 -> csneg w8, wzr, w22, hi
    (0xfffffff0065f65f8, 0x4B1603E8, 0xD503201F),   # neg w8, w22 -> nop
)


class AksSession(Patch):
    id = "kc.aks_session"
    layer = "kc"
    feature = "macos"
    requires = ("kc.j81_clean",)
    note = "AppleSEPKeyStore 会话句柄 -3 按 auid 取登录用户的钥匙包，系统守护进程取设备包"

    def apply(self, ctx, art):
        kernel = Kernel(art)
        data = bytearray(kernel.data)
        for va, old, new in SITES:
            off = kernel.offset(va, 4)
            if struct.unpack_from("<I", data, off)[0] != old:
                raise ValueError("AppleSEPKeyStore 会话解析函数变化")
            struct.pack_into("<I", data, off, new)
        out = ctx.wk("kc.aks-session.raw")
        with open(out, "wb") as f:
            f.write(data)
        return out
