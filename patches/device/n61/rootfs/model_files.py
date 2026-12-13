"""从本机 SystemA 补 N61 机型文件（N56 版的 N61 改名版）。

与 N56 的差别：
  · 所有机型文件名是 N61 / N61AP
  · 法规图是 @2x 的 RegulatoryInfo-N61AP-*_2only_@2x~iphone.png（N56 是 @3x _3only_）
  · 法规型号 A1549→A、A1586→B（iPhone 6 的两个监管型号）
"""
from core.overlay import SourceItem, SourceOverlay

PATHS = (
    "System/Library/LaunchDaemons/com.apple.jetsamproperties.N61.plist",
    "usr/share/firmware/multitouch/N61.mtprops",
    "Library/Audio/Tunings/N61",
    "System/Library/Frameworks/MediaToolbox.framework/N61",
    "System/Library/PrivateFrameworks/ACTFramework.framework/N61",
)
VARIANTS = {"A1549": "A", "A1586": "B", "A1589": "B"}
SUFFIX = "_2only_@2x~iphone.png"


class RootfsN61ModelFiles(SourceOverlay):
    id = "rootfs.model_files"  # N56 / N61 各自的机型文件补丁同名，finish / jetsam 的 requires 通用
    feature = "core"
    scope = "device"
    checkpoint_version = 2
    note = "从本机 SystemA 补 N61 机型文件"
    items = tuple(SourceItem(source="device_s1:" + path, dest=path,
                             op="copy-if-missing", depends_on_signing=False)
                  for path in PATHS) + (
        SourceItem(source="device_s1:System/Library/ProductDocuments/RegulatoryImages",
                   dest="System/Library/ProductDocuments/RegulatoryImages",
                   op="copy", depends_on_signing=False),
        SourceItem(source="device_s1:System/Library/Watchdog/ThermalMonitor.bundle/N61AP.bundle/Info.plist",
                   dest="System/Library/ThermalMonitor/N61AP-Info.plist",
                   op="copy-if-missing", depends_on_signing=False,
                   mode=0o644, uid=0, gid=0, check={"plist": True}),
    )

    def apply(self, ctx, art=None):
        super().apply(ctx, art)
        from patches.device.t7000.impl.rootfs.regulatory_model import reader

        session = ctx.ssh
        helper = self.mount + "/.n61-regulatory-model"
        session.deploy_path(reader(ctx), helper, uid=0, gid=0)
        session.sh(f'chmod 755 "{helper}"')
        try:
            model = session.sh(f'"{helper}"').decode().strip()
        finally:
            session.sh(f'rm -f "{helper}"')
        # SettingsFoundation 的 DeviceVariant 回退到 A；按物理机型对上原厂的认证图。
        variant = VARIANTS.get(model)
        if variant is None:
            raise ValueError("N61 regulatory model is unknown: " + model)
        if variant == "B":
            images = self.mount + "/System/Library/ProductDocuments/RegulatoryImages/"
            session.sh(f'cp -p "{images}RegulatoryInfo-N61AP-B{SUFFIX}" '
                       f'"{images}RegulatoryInfo-N61AP-A{SUFFIX}"')
        ctx.patch_reports[self.id] = {"regulatory_model": model, "regulatory_image_variant": variant}
        session.sync()
