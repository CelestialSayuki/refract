"""14.8 的相机改哪里，做法和原因见 device/s5l8960x/rootfs/camera.py。"""
from patches.device.s5l8960x.rootfs import camera
from patches.device.s5l8960x.rootfs.camera import CMCAPTURE, H6ISP


class Camera(camera.Camera):
    id = "rootfs.camera"
    sites = ((H6ISP, 0x22684, 0x52800100, 0x52800000), (CMCAPTURE, 0x1248fc, 0x0a090289, 0xd503201f))      # and w9, w20, w9
