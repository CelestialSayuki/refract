"""A8X 的 GPU 驱动放进 17，做法见 device/t7001/rootfs/agx.py。"""
from patches.device.t7001.rootfs import agx
from patches.system.ios17.rootfs import gpu_compat

STORAGE_MODE = (
    (0x7b9e8, 0xf9405f25, 0xf9406325),      # AGXA8XTexture initImpl…：ldr x5, [x25, #0xb8 → #0xc0]
    (0xb4e74, 0xf9405ec5, 0xf94062c5),      # AGXTextureLayout initWithDevice:…：ldr x5, [x22, #0xb8 → #0xc0]
)


class Agx(agx.Agx):
    id = "rootfs.agx"
    edits = agx.RENDER_PASS + STORAGE_MODE
    gpu_compat = gpu_compat
