"""N66AP 驱动的输入解包和最终 KC、设备树联检。"""
import hashlib
from pathlib import Path

from core import log
from patches.device.n66.ios16.impl.kc import sep_credential
from patches.device.s8000.impl.dt.dt_patch import check_device, parse
from patches.device.s8000.impl.dt.n66_platform import pcie_updates
from patches.device.s8000.impl.kc.matching import PREFIX, check
from patches.device.s8000.impl.model import hw
from patches.device.t7000.ios16.impl.kc import touch_personality
from patches.lib.kernel import Kernel
from patches.lib.kext_layout import prelink_text_chain, verify_header_chain
from . import hsic_match, pmu, touch_personality as touch

# 以下跨版本映射只在这三份解压后的内核上核对过。
HASHES = {
    "n66": "7648bfbff4ab7782a9ffd8c55effcf9d4dbe6b76b8dfce965c8807a09b73efbc",
    "j71s": "4242a4d2cc20e08bc6abe69546c540a884209e6c85a0638841e592ca1f1e57a2",
    "d21": "d41bdecb25fe2cf95fd59df26dfcff7987504ec51fc0624946bebb4354512659",
}


def bundles(selected):
    return {name for p in selected for name in getattr(p, "bundles", ())}


def unpack(ctx):
    """只解包基底和已选驱动所需的内核，避免部分构建依赖未选的驱动来源。"""
    work = Path(ctx.wk("drivers"))
    work.mkdir(parents=True, exist_ok=True)
    ctx.driver_work = work
    donors = {p.donor for p in ctx.patch_plan["kc"] if getattr(p, "donor", None)}
    for model in ("j71s", *sorted(donors)):
        key = ctx.t["kernel_ref"] if model == "j71s" else model + "_kernel"
        raw = work / f"{model}.raw"
        ctx.tools.img4_extract(ctx.derived(key), raw)
        if hashlib.sha256(raw.read_bytes()).hexdigest() != HASHES[model]:
            log.die(f"{model} 内核与已验证版本不符")
    return work / "j71s.raw"


def verify(ctx, raw):
    """按依赖展开后的实际补丁核对 KC，部分构建也检查保留的驱动和设备树。"""
    work = ctx.driver_work
    dt = work / "DeviceTree.raw"
    # 设备树变换发生在封装前。回读实际启动件，避免拿原机 DT 校验移植后的内核。
    ctx.tools.img4_extract(ctx.wk("boot_DT.img4"), dt)
    tree = parse(dt.read_bytes())["device-tree"]
    device = ctx.t["device"]
    check_device(tree, device)
    final = Kernel(raw)
    original = Kernel(work / "j71s.raw")
    selected = ctx.patch_plan["kc"]
    ids = {p.id for p in selected}
    active = bundles(selected)
    added = {PREFIX + name for name in active}
    expected = set(original.kexts) | added
    actual = set(final.kexts)
    if actual != expected:
        raise ValueError(f"驱动集合不符，缺少 {sorted(expected - actual)}，多出 {sorted(actual - expected)}")
    headers = verify_header_chain(final, added)
    original_headers, _ = prelink_text_chain(original)
    if (original.segs != final.segs or headers[:len(original_headers)] != original_headers
            or len(headers) != len(original_headers) + len(added)):
        raise ValueError("J71s 原有 Mach-O 段或扩展头链发生变化")
    for start, end, owner in original.claims():
        # PMU 和 APFS 由对应补丁复核。ACM 仅允许选中的帧格式差异。
        if owner.split("/")[0] in (pmu.PMU, "com.apple.filesystems.apfs"):
            continue
        expected_bytes = original.read(start, end - start)
        if owner == sep_credential.BUNDLE + "/__TEXT_EXEC" and sep_credential.PATCH_ID in ids:
            expected_bytes = sep_credential.framed(expected_bytes)
        if expected_bytes != final.read(start, end - start):
            raise ValueError(f"原有驱动段发生变化：{owner}")
    model = hw(ctx)
    inactive = set(model.DRIVERS) - active
    mapped = "kc.pmu" in ids
    pmu.verify(original, final, mapped, tristar="kc.n66_tristar" in ids)
    if "kc.hsic_match" in ids:
        hsic_match.verify(original, final, tree)
    if mapped:
        inactive.remove(pmu.DRIVER)
    if "kc.touch" not in ids:
        inactive.add("AppleMultitouchSPI")
        spi = touch_personality.KEXT
        if final.kexts[spi]["IOKitPersonalities"] != original.kexts[spi]["IOKitPersonalities"]:
            raise ValueError("未选触控，但 SPI 匹配表发生变化")
    else:
        touch.validate(final.kexts[touch_personality.KEXT]["IOKitPersonalities"], model)
    dt = {p.id for p in ctx.patch_plan["dt"]}
    pcie = "dt.n66_pcie" in dt
    if pcie and pcie_updates(tree, wifi="dt.n66_wifi" in dt):
        raise ValueError("启动设备树缺少 PCIe 桥匹配名或 WLAN 板载标记，请重建 DT")
    check(tree, final.kexts, model, inactive=inactive, pcie=pcie)
