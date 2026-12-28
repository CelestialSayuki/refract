"""从本机 SystemA 补 A7 的机型文件：13.7 起的 iPad 镜像只带 J81/J82/J96/J97。

iPad 的法规图只有一张 RegulatoryInfo-<机型>AP，不像 iPhone 按型号分 A/B，不需要读型号再换图；深色版和宽度见 regulatory_image.py。
"""
from pathlib import Path

from core.overlay import SourceItem, SourceOverlay
from patches.lib.model import device_model
from patches.device.s5l8960x.rootfs import regulatory_image

PATHS = (
    "System/Library/LaunchDaemons/com.apple.jetsamproperties.{}.plist",
    "usr/share/firmware/multitouch/{}.mtprops",
    "Library/Audio/Tunings/{}",
    "System/Library/Frameworks/MediaToolbox.framework/{}",
    "System/Library/PrivateFrameworks/ACTFramework.framework/{}",
)
IMAGES = "System/Library/ProductDocuments/RegulatoryImages"
OSCAR = "usr/standalone/firmware/oscar/CoreMotionOscarFirmware.image"


class ModelFiles(SourceOverlay):
    id = "rootfs.model_files"
    versions = ("ios13", "ios14", "ios15")
    feature = "core"
    scope = "device"
    note = "从本机 SystemA 补机型文件"

    def items_for(self, ctx):
        model = device_model(ctx)
        paths = [path.format(model) for path in PATHS]
        return (
            *(SourceItem(source="device_s1:" + path, dest=path, op="copy-if-missing", depends_on_signing=False) for path in paths),
            # 一代 M7 的 Oscar 固件：13 只带 oscar2 的，缺了方向传感器全部 device offline。原版系统文件，直接取自 IPSW
            SourceItem(source="ipsw:native:" + OSCAR, dest=OSCAR, op="copy-if-missing", depends_on_signing=False,
                       mode=0o644, uid=0, gid=0),
            SourceItem(source="device_s1:" + IMAGES, dest=IMAGES, op="copy", depends_on_signing=False),
            *(SourceItem(source=f"derive:{name}", dest=f"{IMAGES}/{name}", op="copy", depends_on_signing=False, mode=0o644, uid=0, gid=0)
              for name in regulatory_image.names(model)),
            SourceItem(source=f"device_s1:System/Library/Watchdog/ThermalMonitor.bundle/{model}AP.bundle/Info.plist",
                       dest=f"System/Library/ThermalMonitor/{model}AP-Info.plist", op="copy-if-missing", depends_on_signing=False,
                       mode=0o644, uid=0, gid=0, check={"plist": True}),
        )

    def derive(self, ctx, name, item):
        out = Path(ctx.wk("regulatory"))
        regulatory_image.build(Path(ctx.mount_rootfs(ctx.native)) / IMAGES, out, int(ctx.t["version"][3:]), device_model(ctx))
        return str(out / name)

    def cache_edits(self, ctx, cache):
        return regulatory_image.cache_edits(int(ctx.t["version"][3:]))
