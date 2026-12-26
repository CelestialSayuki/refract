"""每套系统用自己的钥匙包密钥，不动整台设备共用的 BAG1（原因与做法见 patches/lib/keys/bagkey.py）。"""
from core.overlay import SourceItem, SourceOverlay
from patches.lib.keys.bagkey import SOURCE, build_keybagd


class KeybagOwn(SourceOverlay):
    id = "rootfs.keybag_own"
    feature = "core"
    versions = ("ios13", "ios14", "ios15", "ios16", "ios17")
    own_bag_key = True                       # core/flow.py 据此占密钥位、迁移 systembag.kb
    note = "keybagd 用这套系统自己的密钥，登 iCloud、改密码不影响别的系统"
    items = (SourceItem(source="patch:keybag-own", dest=SOURCE, op="patch", depends_on_signing=True,
                        mode=0o755, uid=0, gid=0),)

    def patch(self, ctx, name, item):
        return build_keybagd(ctx)
