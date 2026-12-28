"""N56 相机用户态：15 的 H6ISP 插件 + N56 原生能力表进 System16。"""
from patches.system.ios16.rootfs import camera


class Camera(camera.Camera):
    id = "rootfs.camera"
