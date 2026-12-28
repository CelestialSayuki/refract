"""从本机 SystemA 补机型文件：新系统的镜像里没有本机的 jetsam 表、触控、调音、媒体规格、温控表和法规图。"""
from core.overlay import SourceItem, SourceOverlay
from patches.lib.model import device_model

PATHS = (
    "System/Library/LaunchDaemons/com.apple.jetsamproperties.{}.plist",
    "usr/share/firmware/multitouch/{}.mtprops",
    "Library/Audio/Tunings/{}",
    "System/Library/Frameworks/MediaToolbox.framework/{}",
    "System/Library/PrivateFrameworks/ACTFramework.framework/{}",
)
IMAGES = "System/Library/ProductDocuments/RegulatoryImages"


class ModelFiles(SourceOverlay):
    feature = "core"
    scope = "device"
    note = "从本机 SystemA 补机型文件"

    def items_for(self, ctx):
        model = device_model(ctx)
        return (
            *(SourceItem(source="device_s1:" + path.format(model), dest=path.format(model),
                         op="copy-if-missing", depends_on_signing=False) for path in PATHS),
            SourceItem(source="device_s1:" + IMAGES, dest=IMAGES, op="copy", depends_on_signing=False),
            SourceItem(source=f"device_s1:System/Library/Watchdog/ThermalMonitor.bundle/{model}AP.bundle/Info.plist",
                       dest=f"System/Library/ThermalMonitor/{model}AP-Info.plist",
                       op="copy-if-missing", depends_on_signing=False,
                       mode=0o644, uid=0, gid=0, check={"plist": True}),
        )
