"""N71 原机上电驱动，D21 的 20H392 PCIe/MAV 栈。保留 AppleIPAppender 和 HSIC 限定。"""
from patches.device.s8000.impl.dt.dt_patch import parse, properties
from patches.device.t7000.ios16.impl.kc.transplant import align, apply as linker
from patches.device.t7000.ios16.impl.kc.transplant.core import KC
from patches.lib.kernel import Kernel
from patches.lib.kext_layout import verify_header_chain
from . import bb_layout, wlan

PREFIX = "com.apple.driver.AppleBaseband"
DRIVERS = ("N71", "PCI", "PCIMAVControl", "PCIMAVPDP")
PCIE = "com.apple.driver.AppleEmbeddedPCIE"
PLATFORM = "com.apple.driver.AppleARMPlatform"


def _imports(source, target, d21):
    # N71 与 D20 的 GOT 分别只调用一个 AppleEmbeddedPCIE 接口。通过同版 D20 定位，
    # 以函数序列区分两个只差被调用函数的候选。另一个短函数来自 AppleARMPlatform。
    def pcie(k, name):
        ref, = [v for v in linker.imports(k, PREFIX + name)[0] if k.owner(v)[:2] == (PCIE, "__TEXT_EXEC")]
        return ref

    def aligned(k, owner, address):
        result, = [y + address - x for x, size, y, kind in align.function_map(k, target, owner)
                   if kind == "same" and x <= address < x + size]
        return result

    src, peer = pcie(source, "N71"), pcie(d21, "D20")
    dest = aligned(d21, PCIE, peer)
    arm = 0xfffffff005b57eb0
    if (src != 0xfffffff005f7f0d0 or dest != 0xfffffff005ecd1f8
            or peer != pcie(d21, "D101") or aligned(source, PLATFORM, arm) != 0xfffffff0059e3d68):
        raise ValueError("N71 对 AppleEmbeddedPCIE 或 AppleARMPlatform 的导入不符")
    return {src: dest, arm: 0xfffffff0059e3d68}


def _check_short(report, source, target):
    for owner in {v["owner"] for v in report["weak"] if "address" in v and v["method"] != "override"}:
        def text(k):
            s, = [s for s in k.k.ksegments(owner) if s["name"] == "__TEXT_EXEC"]
            return s["vm"], align._mask(linker._words(k.k.read(s["vm"], s["vs"]))).tobytes()
        x, old = text(source)
        y, new = text(target)
        if old != new or any(v["target"] - y != v["address"] - x for v in report["weak"]
                             if v.get("owner") == owner and "address" in v and v["method"] != "override"):
            raise ValueError(f"{owner} 基带短函数无法按同版代码复核")


def install(ctx, art, patch_id):
    work = ctx.driver_work
    n66, d21 = (KC(work / f"{key}.raw", work) for key in ("n66", "d21"))
    drivers = [(PREFIX + name, n66 if name == "N71" else d21) for name in DRIVERS]
    owners = drivers.copy()
    if any(p.id == "kc.n66_wlan" for p in ctx.patch_plan["kc"]):
        owners.append((wlan.NATIVE, n66))
    sizes = [(s["vs"] + 63) & ~63 for name, k in owners for s in k.k.ksegments(name) if s["name"] == "__TEXT"]
    raw = work / "baseband-layout.raw"
    audio = any(p.id in ("kc.n66_audio", "kc.n66_vibration") for p in ctx.patch_plan["kc"])
    if audio:
        sizes.append(0x2A40)  # CS42L71 的 __TEXT，余下音频头复用 J71s 的原位
    bb_layout.reserve(Kernel(art), raw, sizes, audio=audio)
    target = KC(raw, work)
    overrides = _imports(n66, target, d21)
    current = target
    moved, checks = [], {}
    for bundle, source in drivers:
        out = work / (bundle.split(".")[-1] + ".raw")
        donor = "n66" if source is n66 else "d21"
        verified = {}
        if source is d21 and bundle in (PREFIX + "PCI", PREFIX + "PCIMAVPDP"):
            # 20H392 同版导入。_check_short 再比较完整代码段及每一处段内偏移。
            segments = {("com.apple.iokit.IOSkywalkFamily", "__TEXT_EXEC"),
                        ("com.apple.iokit.IOPCIFamily", "__TEXT_EXEC")}
            verified = {va: "同版代码段和段内偏移复核" for va in linker.imports(source, bundle)[0]
                        if source.owner(va)[:2] in segments}
        report = linker.transplant_kext(current, source, bundle, out, cache_dir=work,
                                        overrides=overrides if source is n66 else {}, moved=moved,
                                        const_prefix=True, verified_weak=verified)
        _check_short(report, source, target)
        if source is d21:
            moved.extend(report["layout"])
        checks[bundle] = dict(source=donor, verified=report["verify"])
        current = out
    ctx.patch_reports[patch_id] = checks
    return current


def verify(ctx, raw):
    k = Kernel(raw)
    tree = parse((ctx.driver_work / "DeviceTree.raw").read_bytes())["device-tree"]
    names = {PREFIX + name for name in DRIVERS}
    if any(p.id == "kc.n66_wlan" for p in ctx.patch_plan["kc"]):
        names.add(wlan.NATIVE)
    old = Kernel(ctx.baseband_input)
    expected = set(old.kexts) | names
    header_count = len(verify_header_chain(old)) + len(names)
    before_audio = k
    if any(p.id in ("kc.n66_audio", "kc.n66_vibration") for p in ctx.patch_plan["kc"]):
        from . import audio
        before_audio = Kernel(ctx.audio_input)
        expected = (expected - set(audio.OLD)) | set(audio.NEW)
        header_count += len(audio.NEW) - len(audio.OLD)
    if (set(k.kexts) != expected or linker.header_slots(k)
            or len(verify_header_chain(k, names)) != header_count
            or before_audio.slide_slots()[:len(old.slide_slots())] != old.slide_slots()):
        raise ValueError("基带扩展集合、头链或原有重定位表不符")
    # 以最终封装输入检查原生相对偏移和移植模块的绝对偏移。
    for name, desc in old.kexts.items():
        if "_PrelinkExecutableLoadAddr" not in desc or "_PrelinkInterfaceUUID" in desc:
            continue
        head = before_audio.kexts[name]["_PrelinkExecutableLoadAddr"]
        for s in before_audio.ksegments(name):
            if s["vs"] and s["fo"] not in (s["vm"] - head, before_audio.offset(s["vm"])):
                raise ValueError(f"{name} 原有段偏移不符")
            for sec in s["sections"]:
                if (sec["size"] and sec["offset"]
                        and sec["offset"] not in (sec["addr"] - head, before_audio.offset(sec["addr"]))):
                    raise ValueError(f"{name} 原有节偏移不符")
    for name in names:
        for s in k.ksegments(name):
            if s["vs"]:
                host, = [h for h in k.segs if h["vm"] <= s["vm"] and s["vm"]+s["vs"] <= h["vm"]+h["fs"]]
                if host["prot"] != s["prot"]:
                    raise ValueError(f"{name} 段权限不符")
    def personality(driver, key):
        return k.kexts[PREFIX + driver]["IOKitPersonalities"]["AppleBaseband" + key]
    node = properties(tree, "baseband")
    endpoint = properties(tree, "arm-io/apcie/pci-bridge2/baseband-pcie")
    control = personality("PCIMAVControl", "PCIMAVControl")
    manager = personality("PCIMAVPDP", "PCIPDPManager")
    if (node.get("compatible") != personality("N71", "N71")["IONameMatch"]
            or endpoint.get("name") != personality("PCI", "PCI")["IONameMatch"]
            or control["chipsetDeviceMap"]["mav13"] != "MHIDeviceLegacy"
            or "mav13" not in manager["constants"] or "com.apple.driver.AppleIPAppender" not in k.kexts
            or any("AppleBasebandN71" not in p["valid_providers"] for p in (control, manager))):
        raise ValueError("N66 的 PCIe 上电、Mav13 控制或 PDP 匹配项不符")
