"""机型短名与机型数值，都取自 devices/<设备>.py，补丁里不写机型分支。

device_model(ctx)   目标机型短名（iPhone 6 Plus → N56），与装哪个系统无关。
hw(ctx 或短名)      该机型的 DEVICE。
"""
from core import target


def device_model(ctx):
    return ctx.t["device"]["model"].upper().removesuffix("AP")


def hw(ctx_or_name):
    return target.device(ctx_or_name.lower()) if isinstance(ctx_or_name, str) else ctx_or_name.t["device"]
