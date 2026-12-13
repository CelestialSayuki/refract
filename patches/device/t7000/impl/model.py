"""机型短名与机型参数。

device_model(ctx)   目标机型短名（iPhone 6 Plus → N56，iPhone 6 → N61），取自设备清单，与装哪个系统无关。
hw(ctx_or_name)     该机型的参数模块 patches/device/t7000/models/<名>.py。
all_models()        已登记的机型短名（按 models/ 下的文件）。
适配同 SoC 的新机型：加一个 models/<名>.py，补丁里不用再写机型分支。
"""
import importlib
from pathlib import Path


def device_model(ctx):
    model = (ctx.t.get("device", {}).get("model") or "n56ap").upper()
    return model[:-2] if model.endswith("AP") else model


def hw(target):
    name = target if isinstance(target, str) else device_model(target)
    try:
        return importlib.import_module(f"patches.device.t7000.models.{name.lower()}")
    except ModuleNotFoundError:
        raise ValueError(f"机型 {name} 没有参数模块：新增 patches/device/t7000/models/{name.lower()}.py") from None


def all_models():
    return tuple(sorted(path.stem.upper() for path in (Path(__file__).resolve().parents[1] / "models").glob("*.py")))
