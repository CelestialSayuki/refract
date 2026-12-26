"""Let the 18H17 CommCenter build a radio personality for N56."""

from core.patch import Patch
from patches.lib.userland.dyld_cache import apply_edits, plan_userland

# libTelephonyUtilDynamic still lists N56 in 18H17: _TelephonyRadiosDetermineRadio gives it
# product 0x11, radio 2 (the same radio group as N61 and N69) and vendor 1.
# libCommCenterBase's GsmRadioPersonality::getHardwareConfiguration (0x1ae4bf9f4) turns the
# product into a HardwareConfiguration with a switch that starts at product 0x1b, so 0x11
# falls through to Unknown (0x33). CommCenter then logs "unrecognized machine/model", loads
# NoBBRadioModule and leaves the baseband in kNoBaseband; nobody boots the modem, which is why
# it sits in 05c6:9008 after AppleBasebandN61 powers it on.
#
# Product 0x1b is N69 (iPhone SE), the nearest phone the switch still knows (radio 2,
# vendor 1, HardwareConfiguration 3). The 13.7 port extended the same switch so that product
# 0x11 lands on the 0x1b case. Here the call that fetches the product is replaced by that
# constant: the image only runs on N56, and the branch taken is the stock N69 one.
#   0x1ae4bfb6c  bl _TelephonyRadiosGetProduct  ->  mov w0, #0x1b
CACHE_EDITS = ((0x1ae4bfb6c, bytes.fromhex("7d000194"), bytes.fromhex("60038052")),)


class BasebandProduct(Patch):
    id = "rootfs.baseband_product"
    layer = "rootfs"
    role = "overlay"
    feature = "baseband"
    requires = ("rootfs.base_stream",)
    note = "CommCenter 把 N56 归入 N69 的硬件配置（dyld cache 一条指令和对应页哈希）"

    def apply(self, ctx, art=None):
        session = ctx.ssh
        session.mount(ctx.t["mounts"]["system_b"], "/mnt6")
        apply_edits(session, "/mnt6", plan_userland(ctx, CACHE_EDITS, owner=self.id))
        session.sync()
