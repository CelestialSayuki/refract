"""从本机 SystemA 补 A8 的机型文件。iPhone 的法规图按型号分 A/B，要读出物理型号换成对应的一张。"""
from core.overlay import SourceItem, SourceOverlay
from patches.lib.model import device_model, hw

PATHS = (
    "System/Library/LaunchDaemons/com.apple.jetsamproperties.{}.plist",
    "usr/share/firmware/multitouch/{}.mtprops",
    "Library/Audio/Tunings/{}",
    "System/Library/Frameworks/MediaToolbox.framework/{}",
    "System/Library/PrivateFrameworks/ACTFramework.framework/{}",
)
IMAGES = "System/Library/ProductDocuments/RegulatoryImages"


class ModelFiles(SourceOverlay):
    id = "rootfs.model_files"
    feature = "core"
    scope = "device"
    checkpoint_version = 2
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

    def apply(self, ctx, art=None):
        super().apply(ctx, art)
        from patches.shared.rootfs.regulatory_model import reader

        session, name, images = ctx.ssh, device_model(ctx), hw(ctx)["regulatory"]
        helper = self.mount + "/.refract-regulatory-model"
        session.deploy_path(reader(ctx), helper, uid=0, gid=0)
        session.sh(f'chmod 755 "{helper}"')
        try:
            model = session.sh(f'"{helper}"').decode().strip()
        finally:
            session.sh(f'rm -f "{helper}"')
        # SettingsFoundation 的 DeviceVariant 回退到 A；按物理型号换成原厂对应的认证图
        variant = images["variants"].get(model)
        if variant is None:
            raise ValueError(f"{name} regulatory model is unknown: {model}")
        if variant == "B":
            prefix = f"{self.mount}/{IMAGES}/RegulatoryInfo-{name}AP-"
            session.sh(f'cp -p "{prefix}B{images["suffix"]}" "{prefix}A{images["suffix"]}"')
        ctx.patch_reports[self.id] = {"regulatory_model": model, "regulatory_image_variant": variant}
        session.sync()
