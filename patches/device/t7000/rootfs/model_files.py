"""从本机 SystemA 补 A8 的机型文件。iPhone 的法规图按型号分 A/B，要读出物理型号换成对应的一张。"""
from core import log
from patches.lib.model import device_model, hw
from patches.shared.rootfs import model_files
from patches.shared.rootfs.model_files import IMAGES


class ModelFiles(model_files.ModelFiles):
    id = "rootfs.model_files"

    def apply(self, ctx, art=None):
        super().apply(ctx, art)
        from patches.device.t7000.rootfs.regulatory_model import reader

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
            log.warn(f"{name} 的型号 {model} 没登记，认证图保留默认的 A")
        if variant == "B":
            prefix = f"{self.mount}/{IMAGES}/RegulatoryInfo-{name}AP-"
            session.sh(f'cp -p "{prefix}B{images["suffix"]}" "{prefix}A{images["suffix"]}"')
        ctx.patch_reports[self.id] = {"regulatory_model": model, "regulatory_image_variant": variant}
        session.sync()
