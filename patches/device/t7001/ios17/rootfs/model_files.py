"""J81 在 17 的相机、相册能力表，其余见 device/t7001/rootfs/model_files.py。"""
from pathlib import Path
import shutil

from patches.device.t7001.rootfs import model_files
from patches.system.ios17.rootfs import avgestalt, capture_session


class ModelFiles(model_files.ModelFiles):
    id = "rootfs.model_files"
    avgestalt = avgestalt

    def derive(self, ctx, name, item):
        path = super().derive(ctx, name, item)
        if Path(path).name != capture_session.FILENAME:
            return path
        output = Path(ctx.wk("capture_session")) / capture_session.FILENAME
        output.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, output)
        return capture_session.convert(output)
