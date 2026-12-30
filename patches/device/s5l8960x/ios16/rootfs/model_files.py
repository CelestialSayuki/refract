"""16 的机型文件：音量、提示音那批表从 MediaToolbox/<机型> 挪到了 MediaExperience/<机型>。

这两个目录用清单 jetsam_base 那台 iPad 的（同为 2048x1536），其中扬声器音量和播放、剪辑的规格限制换成本机的。其余见 device/s5l8960x/rootfs/model_files.py。
"""
from pathlib import Path

from core.overlay import SourceItem
from patches.device.s5l8960x.rootfs import model_files
from patches.lib.model import device_model

TOOLBOX = "System/Library/Frameworks/MediaToolbox.framework"
EXPERIENCE = "System/Library/PrivateFrameworks/MediaExperience.framework"
OWN = {TOOLBOX: ("CameraRollValidator.plist", "MediaValidator.plist", "PassthroughTrimValidator.plist"),
       EXPERIENCE: ("SystemSoundMaximumVolume.plist", "SystemSoundVolumeAdjustment.plist")}


class ModelFiles(model_files.ModelFiles):
    id = "rootfs.model_files"

    def items_for(self, ctx):
        model, sources = device_model(ctx), {}
        for directory, own in OWN.items():
            donor = f"{directory}/{ctx.t['jetsam_base']}"
            sources |= {f"{directory}/{model}/{path.name}": f"derive:{donor}/{path.name}" for path in (Path(ctx.mount_userland()) / donor).iterdir()}
            sources |= {f"{directory}/{model}/{name}": f"device_s1:{TOOLBOX}/{model}/{name}" for name in own}
        return (*(item for item in super().items_for(ctx) if item.dest != f"{TOOLBOX}/{model}"),
                *(SourceItem(source=source, dest=dest, op="copy", depends_on_signing=False, mode=0o644, uid=0, gid=0)
                  for dest, source in sorted(sources.items())))

    def derive(self, ctx, name, item):
        return str(Path(ctx.mount_userland()) / name) if "/" in name else super().derive(ctx, name, item)
