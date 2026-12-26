"""CommCenter 认 N56：产品表扩到产品号 0x11，加原机的 Mav10 固件。"""
from core.overlay import SourceItem, SourceOverlay
from patches.shared.impl.model import hw
from patches.lib.userland.dyld_cache import apply_edits, plan_userland

# 共享缓存地址（J96 17H35）。新表放在 libCommCenterBase 末节后面的空隙里，下标从 0x11 起。
EDITS = (
    (0x1A0F68C20, "00" * 162,
     "0102190219021902190219021902190219021902010219021902680203021902090200006a0000006a00130219021902190219020b0215023b023d02190219021902190219020d02fd011902190219026e001902190219021902fb0105023302ff01070235026e0019021902190219020f02190219021902190219023f026c006c00f50117023702190219021902190243023902f30111024502f101f7014102f901"),
    (0x1A0F03028, "086c0051", "08440051"),      # sub w8, w0, #0x1b → #0x11
    (0x1A0F0302C, "1f190171", "1f410171"),      # cmp w8, #0x46 → #0x50
    (0x1A0F03038, "e90100b0", "290300b0"),      # adrp / add 指向新表
    (0x1A0F0303C, "29593091", "29813091"),
)


def cache_plan(ctx):
    """机型要改表里的项时由 device/<名>/model.py 的 COMMCENTER_13 给出。"""
    edits = [(address, bytes.fromhex(before), bytearray.fromhex(after)) for address, before, after in EDITS]
    slot = hw(ctx).COMMCENTER_13
    if slot:
        offset, value = slot
        edits[0][2][offset:offset + len(value) // 2] = bytes.fromhex(value)
    return plan_userland(ctx, [(a, b, bytes(c)) for a, b, c in edits], owner="rootfs.baseband_compatibility")


class BasebandCompatibility(SourceOverlay):
    id = "rootfs.baseband_compatibility"
    feature = "baseband"
    scope = "version"
    note = "CommCenter N56 产品表和 Mav10 固件"
    items = tuple(SourceItem(source="device_s1:usr/local/standalone/firmware/Baseband/Mav10", dest=dest,
                             op="copy", depends_on_signing=True)
                  for dest in ("usr/local/standalone/firmware/Baseband/Mav10", "usr/standalone/firmware/Baseband/Mav10"))

    def apply(self, ctx, art=None):
        super().apply(ctx, art)
        apply_edits(ctx.ssh, self.mount, cache_plan(ctx))
        ctx.ssh.sync()
