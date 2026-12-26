"""依次移植同版本 Chestnut 和 Pinot，后者依赖前者。"""
from patches.device.s8000.impl.kc.matching import PREFIX
from patches.device.t7000.ios16.impl.kc.transplant.apply import transplant_kext
from patches.device.t7000.ios16.impl.kc.transplant.core import KC

# 对照 N56 的 port_panel。20H392 的 D21 和 J71s 中 AppleARMPlatform 的
# AppleARMFunction、IIC 和 MIPI DSI 元类在各自 Mach-O 段内的偏移一致。
PLATFORM_REFS = {
    "__TEXT_EXEC": (0x3F48, 0x3F88, 0x4100, 0x4238, 0x45E4),
    "__DATA_CONST": (0x1E60, 0x29B8, 0xE508),
    "__DATA": (0x758, 0x760, 0x768),
}


def _platform_refs(kernel):
    segments = {s["name"]: s for s in kernel.ksegments(PREFIX + "AppleARMPlatform")}
    return [segments[name]["vm"] + offset
            for name, offsets in PLATFORM_REFS.items() for offset in offsets]


def apply(ctx, art, step):
    work = ctx.driver_work
    source = KC(work / f"{step.donor}.raw", work)
    art = KC(art, work)
    overrides = dict(zip(_platform_refs(source.k), _platform_refs(art.k)))
    used = set()
    for name in step.bundles:
        out = work / f"{name}.raw"
        report = transplant_kext(art, source, PREFIX + name, out, overrides=overrides,
                                 cache_dir=work, append_header=True)
        used.update(r["address"] for r in report["externals"] if r["method"] == "override")
        if any("address" in row for row in report["weak"]):
            raise ValueError(f"{name} 出现未核对的弱匹配")
        ctx.patch_reports[name] = {"source": step.donor, "verified": report["verify"],
                                   "short_rechecked": 0, "imports": len(report["externals"])}
        art = out
    if used != set(overrides):
        raise ValueError("Chestnut / Pinot 的 AppleARMPlatform 引用不符")
    return art
