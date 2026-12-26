"""hw.model 报型号标识符（iPad5,3），和 Mac 一样；iOS 内核报板号 J81AP。

AuthKit 构造设备信息（X-MMe-Client-Info / serverFriendlyDescription）用 sysctl hw.model，Apple ID 服务器按
"字母+数字,数字"的型号标识符解析设备（MacBookPro16,1、iPad5,3）。板号 J81AP 被截成 "J"，账户设备列表里
显示"此 J"。真 Mac 的 hw.model 就是型号标识符（板号另在 hw.target），这里同样处理。
sysctl_hw_generic 按 oid_arg2 分派（1 = HW_MACHINE → iPad5,3，2 = HW_MODEL → 板号）。把 hw.model 这条 oid 的
arg2 由 2 改成 1，节点编号、名字不变，值取 hw.machine 那支。
2026-12-15 曾撤过一次（怀疑 Apple ID 登录 -7018 是它引起），后经假账号对照：iPad5,3 + macOS 与 J81AP + macOS
的服务器应答一致，-7018 只是"服务器回错误 Status"的通用包装，没有证据指向机型；服务器校验的是系统名。
"""
import struct

from core.patch import Patch
from patches.lib.kernel.image import Kernel

OID_ARG2 = 0xfffffff0070e9528 + 32         # sysctl__hw_model 的 oid_arg2（HW_MODEL）
OLD, NEW = 2, 1                            # HW_MODEL → HW_MACHINE


class HwModelIdentifier(Patch):
    id = "kc.hw_model_identifier"
    layer = "kc"
    feature = "macos"
    settings = {"kernel_mac_identity": True}
    switch = "kernel_mac_identity"
    requires = ("kc.j81_clean",)
    note = "hw.model 返回型号标识符 iPad5,3（Apple ID 设备列表按它显示机型）"

    def apply(self, ctx, art):
        kernel = Kernel(art)
        data = bytearray(kernel.data)
        off = kernel.offset(OID_ARG2, 4)
        if struct.unpack_from("<i", data, off)[0] != OLD:
            raise ValueError("hw.model 的 oid_arg2 不是 HW_MODEL")
        struct.pack_into("<i", data, off, NEW)
        out = ctx.wk("kc.hw-model-identifier.raw")
        with open(out, "wb") as f:
            f.write(data)
        return out
