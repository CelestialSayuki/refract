"""从本机 SystemA 补 J85 机型文件（与 j72/rootfs/model_files.py 相同，只换机型名）。13.7 起的 iPad 镜像只带 J81/J82/J96/J97。

iPad 的法规图只有一张 RegulatoryInfo-J85AP，不像 iPhone 按型号分 A/B，不需要读型号再换图；深色版和宽度见 shared/impl/rootfs/j72_regulatory_image.py（两台共用）。
"""
from pathlib import Path

from core.overlay import SourceItem, SourceOverlay
from patches.shared.impl.rootfs import j72_regulatory_image as regulatory_image

PATHS = (
    "System/Library/LaunchDaemons/com.apple.jetsamproperties.J85.plist",
    "usr/share/firmware/multitouch/J85.mtprops",
    "Library/Audio/Tunings/J85",
    "System/Library/Frameworks/MediaToolbox.framework/J85",
    "System/Library/PrivateFrameworks/ACTFramework.framework/J85",
)

IMAGES = "System/Library/ProductDocuments/RegulatoryImages"
OSCAR = "usr/standalone/firmware/oscar/CoreMotionOscarFirmware.image"


class RootfsJ85ModelFiles(SourceOverlay):
    id = "rootfs.model_files"
    feature = "core"
    scope = "device"
    note = "从本机 SystemA 补 J85 机型文件"
    items = tuple(SourceItem(source="device_s1:" + path, dest=path,
                             op="copy-if-missing", depends_on_signing=False)
                  for path in PATHS) + (
        # 一代 M7 的 Oscar 固件：13 只带 oscar2 的，缺了方向传感器全部 device offline。原版系统文件，直接取自 IPSW
        SourceItem(source="ipsw:native:" + OSCAR, dest=OSCAR, op="copy-if-missing", depends_on_signing=False,
                   mode=0o644, uid=0, gid=0),
        SourceItem(source="device_s1:" + IMAGES,
                   dest=IMAGES,
                   op="copy", depends_on_signing=False),
        *(SourceItem(source=f"derive:{name}", dest=f"{IMAGES}/{name}", op="copy", depends_on_signing=False, mode=0o644, uid=0, gid=0)
          for name in regulatory_image.names("J85")),
        SourceItem(source="device_s1:System/Library/Watchdog/ThermalMonitor.bundle/J85AP.bundle/Info.plist",
                   dest="System/Library/ThermalMonitor/J85AP-Info.plist",
                   op="copy-if-missing", depends_on_signing=False,
                   mode=0o644, uid=0, gid=0, check={"plist": True}),
    )

    def derive(self, ctx, name, item):
        out = Path(ctx.wk("regulatory"))
        regulatory_image.build(Path(ctx.mount_rootfs(ctx.native)) / IMAGES, out, int(ctx.t["build"][:2]) - 4, "J85")
        return str(out / name)
