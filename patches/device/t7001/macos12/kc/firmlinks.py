"""firmlink 编回内核（CONFIG_FIRMLINKS）：系统卷的 /private、/Library 等转到 Data，反查路径给源路径。"""
from core.patch import Patch


class Firmlinks(Patch):
    id = "kc.firmlinks"
    layer = "kc"
    feature = "macos"
    requires = ("kc.j81_clean",)
    after = ("kc.macos_xnu",)               # 旁路表与 xnu 补丁共用 __DATA 段尾，要知道它用到哪
    note = "firmlink：vnode_setasfirmlink/getfirmlink、名字缓存查找跟随、build_path 反查、回收清理"

    def apply(self, ctx, art):
        from patches.device.t7001.macos12.impl.kc.firmlinks import build
        return build(ctx, art)
