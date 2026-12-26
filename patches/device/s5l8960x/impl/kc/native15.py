"""J72 12.5.8 直接搬到 15.8.8 的移植配置（REFRACT_PORT）。"""
from patches.device.s5l8960x.impl.kc.native import facts

globals().update(facts(15))
