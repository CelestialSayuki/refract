"""S8000 机型参数，按设备清单中的板型选择，不能只按产品型号区分。"""
import importlib


def device_model(ctx):
    return ctx.t["device"]["model"].upper().removesuffix("AP")


def hw(target):
    name = target if isinstance(target, str) else device_model(target)
    module = f"patches.device.s8000.models.{name.lower()}"
    try:
        return importlib.import_module(module)
    except ModuleNotFoundError as exc:
        if exc.name != module:
            raise
        raise ValueError(f"S8000 没有机型 {name} 的参数") from None
