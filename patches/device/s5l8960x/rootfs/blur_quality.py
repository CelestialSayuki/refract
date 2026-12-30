"""A7 iPad 的毛玻璃画质，见 shared/rootfs/blur_quality.py。"""
from patches.shared.rootfs import blur_quality


class BlurQuality(blur_quality.BlurQuality):
    id = "rootfs.blur_quality"
