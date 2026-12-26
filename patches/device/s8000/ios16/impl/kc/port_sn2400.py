"""跨版本移植 SN2400，交叉核对短函数的同名类虚表和函数序列。"""
from patches.device.s8000.impl.kc.matching import PREFIX
from patches.device.t7000.ios16.impl.kc.transplant import align
from patches.device.t7000.ios16.impl.kc.transplant.apply import transplant_kext
from patches.device.t7000.ios16.impl.kc.transplant.core import KC


def _pmu_code(kernel):
    return next(s["vm"] for s in kernel.ksegments(PREFIX + "AppleARMPMU") if s["name"] == "__TEXT_EXEC")


def apply(ctx, art, step):
    name, = step.bundles
    bundle = PREFIX + name
    work = ctx.driver_work
    source = work / f"{step.donor}.raw"
    out = work / f"{name}.raw"
    native, target = KC(source, work), KC(art, work)
    # N56 的两个 SN2400 父类短函数。对照 19H422 和 20H392 的 AppleARMPMU，
    # 在这段代码里目标偏移增加 0x28；使用 J71s 自己的段基址。
    src, dst = _pmu_code(native.k), _pmu_code(target.k)
    overrides = {src + 0xA348: dst + 0xA370, src + 0xA368: dst + 0xA390}
    verified = dict.fromkeys(
        (0xfffffff005d62430, 0xfffffff005d62444, 0xfffffff005d6245c, 0xfffffff005d62460,
         0xfffffff005d624a4, 0xfffffff005d6252c, 0xfffffff005d62548),
        "19H422 SN2400 短函数，下方按虚表槽或函数序列逐项复核")
    report = transplant_kext(target, native, bundle, out, overrides=overrides, cache_dir=work,
                             append_header=True, verified_weak=verified)
    # 短指令序列的匹配必须另外得到同名类同槽或函数序列的支持。
    short = [r for r in report["weak"] if "address" in r]
    checked = {r["address"] for r in short}
    short.extend(r for r in report["externals"] if r["method"] == "override" and r["address"] not in checked)
    for owner in {r["owner"] for r in short}:
        slots = align._slot_map(native, target, owner)
        functions = align.function_map(native, target, owner)
        for row in short:
            if row["owner"] != owner:
                continue
            a, b = row["address"], row["target"]
            if slots.get(a) != b and not any(
                    x <= a < x + size and y + a - x == b for x, size, y, _ in functions):
                raise ValueError(f"{name} 的 {owner} 短函数无法复核")
    ctx.patch_reports[name] = {"source": step.donor, "verified": report["verify"],
                               "short_rechecked": len(short), "imports": len(report["externals"])}
    return out
