"""A7 原机 12.5.8 驱动搬进 15.8.8 的移植配置（REFRACT_PORT）。"""
from patches.device.s5l8960x.kc.native import facts

globals().update(facts(15))
