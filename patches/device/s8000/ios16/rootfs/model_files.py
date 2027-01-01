"""iPhone 8 Plus 的系统镜像里没有的 N66 机型文件，取自原机 15.8.8 的 IPSW。

彩色表情：16 按机型在 Fonts/Core 和 Fonts/CoreAddition 两处找，N66 走前一处，镜像里只有后一处，找不到就显示成方框，补一个硬链接。
"""
from pathlib import Path
import shutil

from core.patch import Patch
from patches.lib.model import device_model
from patches.shared.rootfs import regulatory_model
from patches.system.ios16.rootfs.common import native, system

PATHS = (
    "System/Library/LaunchDaemons/com.apple.jetsamproperties.{}.plist",
    "System/Library/ThermalMonitor/{}AP-Info.plist",
    "usr/share/firmware/multitouch/{}.mtprops",
    "Library/Audio/Tunings/{}",
    "System/Library/Frameworks/MediaToolbox.framework/{}",
    "System/Library/PrivateFrameworks/ACTFramework.framework/{}",
    "System/Library/PrivateFrameworks/CMCapture.framework/{}",
    "System/Library/PrivateFrameworks/ToneLibrary.framework/Vibrations/Other/Modern/{}",
    "System/Library/PrivateFrameworks/ToneLibrary.framework/Vibrations/Synchronized/{}",
    "System/Library/ProductDocuments/RegulatoryImages/RegulatoryInfo-{}AP-*",
    "usr/lib/bbmasks/{}_*.dmc",                                          # 基带诊断
)
FONTS = "System/Library/Fonts"


def layer(ctx, name, source, patterns):
    """把 source（系统卷）里的这些文件和目录抄成一层，返回目录。"""
    root = Path(ctx.wk(f"layers/{name}"))
    shutil.rmtree(root, ignore_errors=True)
    for pattern in patterns:
        found = sorted(source.glob(pattern))
        if not found:
            raise ValueError(f"原机系统里没有 {pattern}")
        for path in found:
            dest = root / path.relative_to(source)
            dest.parent.mkdir(parents=True, exist_ok=True)
            (shutil.copytree if path.is_dir() else shutil.copy)(path, dest)
    return root


class ModelFiles(Patch):
    id = "rootfs.model_files"
    layer = "rootfs"
    role = "overlay"
    requires = ("rootfs.base_stream",)
    note = "原机的机型文件"

    def apply(self, ctx, art=None):
        rd, mnt = ctx.ssh, system(ctx)
        rd.deploy_layer(layer(ctx, "model_files", native(ctx), [path.format(device_model(ctx)) for path in PATHS]))
        model, variant = regulatory_model.select(ctx, mnt)
        ctx.patch_reports[self.id] = {"regulatory_model": model, "regulatory_image_variant": variant}
        rd.sh(f'ln -f "{mnt}/{FONTS}/CoreAddition/AppleColorEmoji-160px.ttc" "{mnt}/{FONTS}/Core/AppleColorEmoji.ttc"')
        rd.sync()
