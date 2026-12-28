"""14.8 的机型文件：法规图的宽度和页边距改在哪，见 device/s5l8960x/rootfs/regulatory_image.py。"""
from patches.device.s5l8960x.rootfs import model_files


class ModelFiles(model_files.ModelFiles):
    id = "rootfs.model_files"
    regulatory_width = 2016
    regulatory_page = (0x1a2867c04, 0x1a286c5a4, 0x1a2867c34, 0x1a2867c40, 22, 0x1a2861740)
