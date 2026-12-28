"""13.7 的相机改哪里，做法和原因见 device/s5l8960x/rootfs/camera.py。"""
from patches.device.s5l8960x.rootfs import camera
from patches.device.s5l8960x.rootfs.camera import CELESTIAL, H6ISP, NATIVE


class Camera(camera.Camera):
    id = "rootfs.camera"
    sites = ((H6ISP, 0x2266c, 0x52800100, 0x52800000), (CELESTIAL, 0xc6810, 0x0a0802c8, 0x2a0803e8))      # mov w0, #8；and w8, w22, w8 → mov w8, w8
    directory, single_output = NATIVE, False
