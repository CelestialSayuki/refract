"""15.8.8 的机型文件：法规图的宽度和页边距改在哪，见 device/s5l8960x/rootfs/regulatory_image.py。"""
from patches.device.s5l8960x.rootfs import model_files


class ModelFiles(model_files.ModelFiles):
    id = "rootfs.model_files"
    regulatory_width = 2016
    regulatory_page = (0x1af2be758, 0x1af2c3480, 0x1af2be778, 0x1af2be788, 8, 0x1af2b7740)
