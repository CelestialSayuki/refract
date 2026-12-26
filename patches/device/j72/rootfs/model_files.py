"""从本机 SystemA 补 J72 机型文件（对照 n56/rootfs/model_files.py）。13.7 的 iPad 镜像只带 J81/J82/J96/J97。

iPad 的法规图只有一张 RegulatoryInfo-J72AP，不像 iPhone 按型号分 A/B，不需要读型号再换图；深色版和宽度见 shared/impl/rootfs/j72_regulatory_image.py。
"""
from pathlib import Path

from core.overlay import SourceItem, SourceOverlay
from patches.shared.impl.rootfs import j72_regulatory_image as regulatory_image

PATHS = (
    "System/Library/LaunchDaemons/com.apple.jetsamproperties.J72.plist",
    "usr/share/firmware/multitouch/J72.mtprops",
    "Library/Audio/Tunings/J72",
    "System/Library/Frameworks/MediaToolbox.framework/J72",
    "System/Library/PrivateFrameworks/ACTFramework.framework/J72",
)

IMAGES = "System/Library/ProductDocuments/RegulatoryImages"
OSCAR = "usr/standalone/firmware/oscar/CoreMotionOscarFirmware.image"


class RootfsJ72ModelFiles(SourceOverlay):
    id = "rootfs.model_files"
    feature = "core"
    scope = "device"
    note = "从本机 SystemA 补 J72 机型文件"
    items = tuple(SourceItem(source="device_s1:" + path, dest=path,
                             op="copy-if-missing", depends_on_signing=False)
                  for path in PATHS) + (
        # 一代 M7 的 Oscar 固件：13 只带 oscar2 的，缺了方向传感器全部 device offline。原版系统文件，直接取自 IPSW
        SourceItem(source="ipsw:j72:" + OSCAR, dest=OSCAR, op="copy-if-missing", depends_on_signing=False,
                   mode=0o644, uid=0, gid=0),
        SourceItem(source="device_s1:" + IMAGES,
                   dest=IMAGES,
                   op="copy", depends_on_signing=False),
        *(SourceItem(source=f"derive:{name}", dest=f"{IMAGES}/{name}", op="copy", depends_on_signing=False, mode=0o644, uid=0, gid=0)
          for name in (regulatory_image.NAME, regulatory_image.DARK)),
        SourceItem(source="device_s1:System/Library/Watchdog/ThermalMonitor.bundle/J72AP.bundle/Info.plist",
                   dest="System/Library/ThermalMonitor/J72AP-Info.plist",
                   op="copy-if-missing", depends_on_signing=False,
                   mode=0o644, uid=0, gid=0, check={"plist": True}),
    )

    def derive(self, ctx, name, item):
        out = Path(ctx.wk("regulatory"))
        regulatory_image.build(Path(ctx.mount_rootfs("j72")) / IMAGES, out, int(ctx.t["build"][:2]) - 4)
        return str(out / name)
