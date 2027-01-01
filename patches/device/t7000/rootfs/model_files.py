"""从本机 SystemA 补 A8 的机型文件。iPhone 的法规图按型号分几张，见 shared/rootfs/regulatory_model.py。"""
from patches.shared.rootfs import model_files, regulatory_model


class ModelFiles(model_files.ModelFiles):
    id = "rootfs.model_files"

    def apply(self, ctx, art=None):
        super().apply(ctx, art)
        model, variant = regulatory_model.select(ctx, self.mount)
        ctx.patch_reports[self.id] = {"regulatory_model": model, "regulatory_image_variant": variant}
        ctx.ssh.sync()
