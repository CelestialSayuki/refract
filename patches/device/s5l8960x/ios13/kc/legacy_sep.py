"""iOS 12 SEP 兼容：设备跑的是 12.5.8 的 SEP 固件，13 内核的 class-M 请求和 v1 请求体它不认，加密 Data 挂不上。
改的都是 J96 13.7 原有 kext（AppleSEPKeyStore、APFS），与 N56 的 13 完全相同，直接用那份实现（原字节逐处核对）。"""
from core.patch import Patch


class KcLegacySep(Patch):
    id = "kc.legacy_sep"
    layer = "kc"
    feature = "core"
    scope = "version"
    requires = ("kc.a7_kexts",)
    note = "旧 SEP 协议兼容（加密 Data）"

    def apply(self, ctx, art):
        from patches.system.ios13.impl.kc.legacy_sep import build
        return str(build(art, ctx.wk("kc.legacy-sep.raw")))
