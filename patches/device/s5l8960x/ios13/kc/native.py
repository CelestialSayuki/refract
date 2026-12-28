"""A7 原机 12.5.8 驱动搬进 13.7 的移植配置（REFRACT_PORT）。"""
from core import firmware
from patches.device.s5l8960x.kc import kernel_functions
from patches.device.s5l8960x.kc.native_source import *                  # noqa: F401,F403
from patches.device.s5l8960x.kc.native_source import MANUAL as _MANUAL
from patches.lib.kernel.image import Kernel

NAME = "j72-ios13"
K13_PATH = "j96-17H35/kernel.raw"
CTOR13 = 0xfffffff0075b846c
MANUAL = {**kernel_functions.found(13, Kernel(firmware.get(K13_PATH)).symbols()), **_MANUAL}
