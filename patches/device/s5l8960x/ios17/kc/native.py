"""A7 原机 12.5.8 驱动搬进 tvOS 17.6.1 内核的移植配置（REFRACT_PORT）。旧无线框架（corecapture、IO80211Family）还没列进来。"""
from patches.device.s5l8960x.kc.native import facts

globals().update(facts(17))
