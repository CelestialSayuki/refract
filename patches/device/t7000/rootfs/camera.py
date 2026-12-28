"""A8 iPhone 的相机：原机的能力表放进 CMCapture。

13 从 MediaToolbox.framework/<机型>/ 读能力表，rootfs.model_files 已补在那里。14 起改由 CMCapture 按机型名读自己框架里的目录，
目录不存在就用 Default；Default 只有旧式预设、没有 MultiStream 格式表，相机 App 报 unsupported session preset、加不上输入。
"""
from pathlib import Path

from core.overlay import SourceItem, SourceOverlay
from patches.lib.model import device_model
from patches.lib.userland.camera import DEST, FILENAMES, SOURCE, convert


class Camera(SourceOverlay):
    id = "rootfs.camera"
    versions = ("ios14", "ios15")
    note = "本机相机能力表放进 CMCapture"

    def items_for(self, ctx):
        dest, plist = DEST.format(device_model(ctx)), dict(op="copy", depends_on_signing=False, mode=0o644, uid=0, gid=0, check={"plist": True})
        return (SourceItem(source="derive:session", dest=f"{dest}/{FILENAMES[0]}", **plist),
                SourceItem(source=f"device_s1:{SOURCE.format(device_model(ctx))}/{FILENAMES[1]}", dest=f"{dest}/{FILENAMES[1]}", **plist))

    def derive(self, ctx, name, item):
        output = Path(ctx.wk("camera")) / FILENAMES[0]
        output.parent.mkdir(parents=True, exist_ok=True)
        source = Path(ctx.donor_dir or ctx.mount_rootfs(ctx.native)) / SOURCE.format(device_model(ctx)) / FILENAMES[0]
        output.write_bytes(convert(source.read_bytes()))
        return str(output)
