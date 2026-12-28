"""13：产品表扩到 0x11。机型要改表里的项时由 devices/<设备>.py 的 commcenter_13 给出。
"""
from core.overlay import SourceItem
from patches.device.t7000.rootfs import baseband_product
from patches.lib.model import hw

LOGGING = "System/Library/Preferences/Logging/Subsystems/"


class BasebandProduct(baseband_product.BasebandProduct):
    id = "rootfs.baseband_product"
    items = tuple(SourceItem(source="target:" + path, dest=path, op="delete", depends_on_signing=False,
                             check={"exists": False, "nonzero": False})
                  for path in (f"{LOGGING}com.apple.{name}.plist" for name in ("CommCenter", "telephony.bb", "telephony.abm")))
    # 新表放在 libCommCenterBase 末节后面的空隙里，下标从 0x11 起
    edits = (
        (0x1a0f68c20, "00" * 162,
         "0102190219021902190219021902190219021902010219021902680203021902090200006a0000006a00130219021902190219020b0215023b023d02190219021902190219020d02fd011902190219026e001902190219021902fb0105023302ff01070235026e0019021902190219020f02190219021902190219023f026c006c00f50117023702190219021902190243023902f30111024502f101f7014102f901"),
        (0x1a0f03028, "086c0051", "08440051"),      # sub w8, w0, #0x1b → #0x11
        (0x1a0f0302c, "1f190171", "1f410171"),      # cmp w8, #0x46 → #0x50
        (0x1a0f03038, "e90100b0", "290300b0"),      # adrp / add 指向新表
        (0x1a0f0303c, "29593091", "29813091"),
    )

    def cache_edits(self, ctx, cache):
        (address, before, table), *rest = super().cache_edits(ctx, cache)
        if "commcenter_13" in hw(ctx):
            offset, value = hw(ctx)["commcenter_13"]
            value = bytes.fromhex(value)
            table = table[:offset] + value + table[offset + len(value):]
        return [(address, before, table), *rest]
