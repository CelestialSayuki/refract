"""iPhone 6 / 6 Plus 的毛玻璃画质，见 shared/rootfs/blur_quality.py。

照 12.5.8：两台的动态毛玻璃都是中档；桌面毛玻璃只有 6 Plus 在名单上，15 起同类的 Plus 机型（6s Plus 等）羽化用低档。其余几份名单只有 iPad。
"""
from patches.lib.model import device_model
from patches.shared.rootfs import blur_quality

PARTS = {"N61": {"ios15": ("animated",), "ios16": ("animated",)},
         "N56": {"ios13": ("home",), "ios14": ("home",), "ios15": ("animated", "feather"), "ios16": ("animated", "feather")}}


class BlurQuality(blur_quality.BlurQuality):
    id = "rootfs.blur_quality"

    def parts(self, ctx):
        return PARTS[device_model(ctx)].get(ctx.t["version"], ())
