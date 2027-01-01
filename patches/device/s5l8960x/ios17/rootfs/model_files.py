"""和 16 相同，见 device/s5l8960x/ios16/rootfs/model_files.py。"""
from patches.device.s5l8960x.ios16.rootfs import model_files


class ModelFiles(model_files.ModelFiles):
    id = "rootfs.model_files"
