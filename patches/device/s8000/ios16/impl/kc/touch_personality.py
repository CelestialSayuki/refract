"""在 J71s SPI 驱动上注册 N66 触控匹配项。"""
from patches.device.s8000.impl.kc.matching import PREFIX
from patches.device.s8000.impl.model import hw
from patches.device.t7000.ios16.impl.kc import touch_personality
from patches.lib.kernel import Kernel


def validate(entries, model):
    for name, (compatible, merge) in model.TOUCH_PANELS.items():
        entry = entries.get(name, {})
        if (entry.get("CFBundleIdentifier") != touch_personality.KEXT
                or entry.get("IOClass") != "AppleMultitouchN1SPI"
                or entry.get("IOProviderClass") != "AppleARMSPIDevice"
                or entry.get("IONameMatch") != [compatible]
                or entry.get("mt-merge-personality") != merge):
            raise ValueError(f"触控匹配项与 N66AP 原厂配置不符：{name}")


def apply(ctx, art):
    """启动时 compatible 可从 multi-touch,n66,2 变为 multi-touch,n66，两种面板使用不同固件。"""
    model = hw(ctx)
    profile = ctx.t["native"]["profile"]
    source = Kernel(ctx.driver_work / f"{profile}.raw")
    entries = source.kexts[PREFIX + model.TOUCH_KEXT]["IOKitPersonalities"]
    validate(entries, model)
    k = Kernel(art)
    anchor = touch_personality.ANCHOR
    empty = anchor + touch_personality.EMPTY
    if k.xml.count(empty) != 1:
        raise ValueError("J71sAP SPI 驱动没有唯一的空匹配表")
    personalities = {name: entries[name] for name in model.TOUCH_PANELS}
    xml = k.xml.replace(empty, anchor + touch_personality._xml(personalities).encode())
    segment = next(s for s in k.segs if s["name"] == "__PRELINK_INFO")
    if len(xml) >= segment["fs"]:
        raise ValueError("触控配置超出内核元数据段")
    data = bytearray(k.data)
    data[segment["fo"]:segment["fo"] + segment["fs"]] = xml.ljust(segment["fs"], b"\0")
    out = ctx.driver_work / "touch.raw"
    out.write_bytes(data)
    if Kernel(out).kexts[touch_personality.KEXT]["IOKitPersonalities"] != personalities:
        raise ValueError("触控配置读回不一致")
    ctx.patch_reports["kc.touch"] = {"source": profile, "panels": dict(model.TOUCH_PANELS.values())}
    return out
