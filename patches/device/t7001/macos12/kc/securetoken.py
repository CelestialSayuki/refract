"""软件 SecureToken：补 APFS 解锁记录 selector 与 AppleKeyStore FileVault verifier selector。

opendirectoryd 的 PlistFile 建 SecureToken：AKS 0x54/0x11 查 owner → 0x4c 建 verifier → 0x4a 建 access token（写
/var/db/secureaccesstoken.plist）→ APFS SetUnlockRecord（sel 0x10）→ GetVEKState（0x13）；登录/认证时
GetUnlockRecord（0x0d）+ AKS 0x4b 验口令；改密码 0x4d 换包；删用户 RemoveUnlockRecord（0x11）。
iOS 内核两边都在入口拒绝（apfs 分发表空项 EINVAL、AKS 门控 default e00002c2），这里补软件实现：
记录存 Data 卷 /private/var/db/refract-unlockrecords（root 0600），verifier = 盐 + PBKDF2-HMAC-SHA256，
不碰卷 keybag、不绑定真卷密钥（做不了 FileVault 与启动前解锁）。实现见 impl/kc/securetoken.{c,S,py}。
"""
from core.patch import Patch


class SecureToken(Patch):
    id = "kc.securetoken"
    layer = "kc"
    feature = "macos"
    requires = ("kc.j81_clean",)
    after = ("kc.firmlinks", "kc.macos_xnu", "kc.apfs_container_scheme")   # 共用 __DATA 段尾；同改 prelink plist
    note = "软件 SecureToken：APFS 解锁记录与 AKS verifier（记录存 Data 卷 root-only 文件）"

    def apply(self, ctx, art):
        from patches.device.t7001.macos12.impl.kc.securetoken import build
        return build(ctx, art)
