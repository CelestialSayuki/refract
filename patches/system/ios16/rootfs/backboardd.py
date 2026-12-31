"""16.7.16 backboardd 忽略没有 Placement 的接近传感器服务，不再把 NSNull 当包装器用。

接近传感器集成在触摸控制器里的机型（N56、N66）：mtmergeprops 加载 <机型>.mtprops 固件后，MultitouchHID 给
触摸服务加上 (0xff00, 8) 的 usage pair。16 的 backboardd 只认独立接近传感器：
-[BKHIDUISensorServiceMatchingWrapper matcher:servicesDidMatch:] 用 bs_map: 把服务映射成包装器，
接近传感器的工厂块在 Placement != 1 时记 "ignoring discrete prox service ... not top placement" 并返回 nil，
bs_map: 把 nil 存成 NSNull，随后 _applyUIMode:toWrappers: 发 applyUIMode: 给 NSNull，backboardd abort，
SpringBoard 跟着反复重启（第 28 轮，-[NSNull applyUIMode:]）。

改法：0x1000607ec 的 bl bs_map: 换成同签名的 bl bs_compactMap:（backboardd 自带 stub），nil 直接丢弃。
"""
from pathlib import Path

from core.overlay import SourceItem, SourceOverlay
from patches.lib.epitaxy import isa
from patches.lib.userland import macho_patch

BACKBOARDD = "usr/libexec/backboardd"
SITE = 0x607EC                 # 0x1000607ec，文件偏移 = 虚拟地址 - 0x100000000
BS_MAP = 0x96120               # stub: bs_map:
BS_COMPACT_MAP = 0x96080       # stub: bs_compactMap:


class Backboardd(SourceOverlay):
    """各芯片继承它，写 id 和另外要改的（edits）。"""
    feature = "core"
    note = "backboardd 忽略集成接近传感器服务"
    items = (SourceItem(source="patch:backboardd", dest=BACKBOARDD, op="patch", depends_on_signing=True, mode=0o755, uid=0, gid=0),)
    edits = ()

    def patch(self, ctx, name, item):
        output = Path(ctx.wk("backboardd")) / name
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(macho_patch.edit((Path(ctx.mount_userland()) / BACKBOARDD).read_bytes(),
                                            ((SITE, isa.bl(SITE, BS_MAP), isa.bl(SITE, BS_COMPACT_MAP)), *self.edits), name))
        macho_patch.sign(output, macho_patch.PRESERVE, *macho_patch.PAGE_4K, verify=True)
        return str(output)
