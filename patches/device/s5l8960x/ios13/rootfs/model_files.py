"""13.7 的机型文件：法规图的宽度（按原尺寸显示，不补边），见 device/s5l8960x/rootfs/regulatory_image.py。"""
from patches.device.s5l8960x.rootfs import model_files


class ModelFiles(model_files.ModelFiles):
    id = "rootfs.model_files"
    regulatory_width = 590
