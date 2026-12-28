"""从本机 SystemA 补 A7 的机型文件：13.7 起的 iPad 镜像只带 J81/J82/J96/J97。

iPad 的法规图只有一张 RegulatoryInfo-<机型>AP，不像 iPhone 按型号分 A/B，不需要读型号再换图；深色版和宽度见 regulatory_image.py。
"""
from pathlib import Path

from core.overlay import SourceItem
from patches.device.s5l8960x.rootfs import regulatory_image
from patches.lib.model import device_model
from patches.shared.rootfs import model_files
from patches.shared.rootfs.model_files import IMAGES

OSCAR = "usr/standalone/firmware/oscar/CoreMotionOscarFirmware.image"


class ModelFiles(model_files.ModelFiles):
    regulatory_width = 895      # 法规图连透明边的宽度
    regulatory_page = None      # 要改页边距的系统填，见 regulatory_image.cache_edits

    def items_for(self, ctx):
        return (
            *super().items_for(ctx),
            # 一代 M7 的 Oscar 固件：13 只带 oscar2 的，缺了方向传感器全部 device offline。原版系统文件，直接取自 IPSW
            SourceItem(source="ipsw:native:" + OSCAR, dest=OSCAR, op="copy-if-missing", depends_on_signing=False,
                       mode=0o644, uid=0, gid=0),
            *(SourceItem(source=f"derive:{name}", dest=f"{IMAGES}/{name}", op="copy", depends_on_signing=False, mode=0o644, uid=0, gid=0)
              for name in regulatory_image.names(device_model(ctx))),
        )

    def derive(self, ctx, name, item):
        out = Path(ctx.wk("regulatory"))
        regulatory_image.build(Path(ctx.mount_rootfs(ctx.native)) / IMAGES, out, self.regulatory_width, device_model(ctx))
        return str(out / name)

    def cache_edits(self, ctx, cache):
        return regulatory_image.cache_edits(self.regulatory_page) if self.regulatory_page else ()
