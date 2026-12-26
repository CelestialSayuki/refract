"""N66AP 19H422 音频栈。CS42L71 与 CS35L19 要用同版的 EmbeddedAudio 类布局。"""
from patches.device.t7000.ios16.impl.kc import port_audio15, strip_tv
from patches.device.t7000.ios16.impl.kc.transplant import align, apply as linker
from patches.device.t7000.ios16.impl.kc.transplant.core import KC, Resolver, imports
from patches.lib.kernel import Kernel
from patches.lib.kext_layout import verify_header_chain
from . import bb_layout, wlan

PREFIX = "com.apple.driver."
COMMON = (PREFIX + "AppleEmbeddedAudioLibs", "com.apple.iokit.AppleARMIISAudio",
          PREFIX + "AppleEmbeddedAudio", PREFIX + "AppleCSEmbeddedAudio")
MIKEY = PREFIX + "AppleMikeyBusAudio"
AMP = PREFIX + "AppleCS35L19Amp"
CODEC = PREFIX + "AppleCS42L71Audio"
OLD = (*COMMON, PREFIX + "AppleCS42L81Audio", MIKEY)
NEW = (*COMMON, AMP, CODEC, MIKEY)
HID = "com.apple.iokit.IOHIDFamily"
# J71s 20H392，在基类的调用点复核 16 新增的三个虚函数槽。
HID_SITES = (
    (0xfffffff005aeb5a0, 0xf9433507, "IOHIDDevice", 205),
    (0xfffffff005aeb5bc, 0xf9433906, "IOHIDDevice", 206),
    (0xfffffff005aeaf20, 0xf9433908, "IOHIDDevice", 206),
    (0xfffffff005ae45f4, 0xf9433508, "IOHIDDevice", 205),
    (0xfffffff005b05180, 0xf9436435, "IOHIDEventService", 217),
)
# 逐类对照 19H422 与 20H392 的提供者，函数位置变化，父类接口保持兼容。
GROUPS = {(name, "__TEXT_EXEC") for name in (
    PREFIX + "AppleIISController", HID, "com.apple.iokit.IOAudio2Family",
    "com.apple.iokit.IOMikeyBusFamily", "com.apple.iokit.IOAccessoryManager"
)} | {(PREFIX + "AppleARMPlatform", "__DATA_CONST")}


def remove_ipad_stack(src, out):
    k = Kernel(src)
    index = strip_tv._Index(strip_tv._ranges(k, OLD))
    strip_tv._check_refs(strip_tv.scan_refs(k, k.data, index))
    data = bytearray(k.data)
    slots, _ = strip_tv.rewrite_slots(k, index)
    strip_tv.patch_info(k, data, strip_tv.rewrite_plist(k, set(OLD)), slots)
    strip_tv.strip_data(k, data, OLD)
    out.write_bytes(data)
    strip_tv.verify(k, out, OLD, index)


def mappings(source, target, bundle, moved):
    # 栈内引用只用同一施主的精确段映射。其余短函数须能按同名类同槽或函数序列复核。
    ext = imports(source, bundle)[0]
    internal = {a for a in ext if source.owner(a)[0] in NEW}
    if any(linker._layout_target(moved, a) is None for a in internal):
        raise ValueError(f"{bundle} 引用了尚未链接的音频驱动")
    overrides, _ = align.auto_overrides(source, target, bundle, skip=internal)
    resolver = Resolver(source, target)
    rows = [dict(address=a, **resolver.resolve(a)) for a in sorted(ext)
            if a not in internal and a not in overrides]
    resolver.narrow(rows)
    weak = [r for r in rows if linker._is_weak_row(r)]
    verified = dict.fromkeys(GROUPS, "跨版本提供者按接口分别定位")
    for owner in {r["owner"] for r in weak}:
        slots = align._slot_map(source, target, owner)
        funcs = align.function_map(source, target, owner)
        for row in weak:
            if row["owner"] != owner:
                continue
            a, b = row["address"], row["target"]
            if a in slots:
                # HID 的旧 handleReport 在 16 成为转发入口，不能按函数正文匹配。
                overrides[a] = slots[a]
            elif any(x <= a < x + size and y + a - x == b and (kind == "same" or x == a)
                     for x, size, y, kind in funcs):
                verified[a] = "函数序列对齐"
            else:
                raise ValueError(f"{bundle} 对 {owner} 的短函数 {a:#x} 无法复核")
    return overrides, verified


def personalities(bundle, audio, vibration):
    if bundle == AMP and audio != vibration:
        return {"AppleCS35L19Audio": {"IONameMatch": ["audio-speaker" if audio else "audio-actuator"]}}
    if bundle == CODEC and not audio:
        return {"AppleCS42L71Audio": None}
    return None


def install(ctx, art):
    work = ctx.driver_work
    ids = {step.id for step in ctx.patch_plan["kc"]}
    audio, vibration = "kc.n66_audio" in ids, "kc.n66_vibration" in ids
    wifi = "kc.n66_wlan" in ids
    ctx.audio_input = art
    source = KC(work / "n66.raw", work)
    if "kc.n66_baseband" not in ids:
        layout = work / "audio-layout.raw"
        bb_layout.reserve(Kernel(art), layout, [0x2a40] + ([0x9340] if wifi else []), audio=True)
        art = layout
    ctx.audio_layout = art
    current = work / "audio-empty.raw"
    remove_ipad_stack(art, current)
    moved, reports = [], {}
    for name in NEW:
        out = work / (name.split(".")[-1] + ".raw")
        target = KC(current, work)
        overrides, verified = mappings(source, target, name, moved)
        # Mikey 的常量必须放只读区。没有 WLAN 时末尾较大的头槽也全部用完。
        report = linker.transplant_kext(
            target, source, name, out, cache_dir=work, moved=moved,
            const_prefix=name == MIKEY or (not wifi and name == CODEC),
            personalities=personalities(name, audio, vibration),
            overrides=overrides, verified_weak=verified)
        moved.extend(report["layout"])
        reports[name] = report["verify"]
        current = out
    shared = port_audio15.hid_devirtualize(current, work, sites=HID_SITES, legacy=NEW)
    for step in ("kc.n66_audio", "kc.n66_vibration"):
        if step in ids:
            ctx.patch_reports[step] = dict(drivers=reports, hid=shared, audio=audio, vibration=vibration)
    return current


def verify(ctx, raw):
    from patches.device.s8000.impl.dt.dt_patch import compatibles, parse, properties
    ids = {p.id for p in ctx.patch_plan["kc"]}
    audio, vibration = "kc.n66_audio" in ids, "kc.n66_vibration" in ids
    before = Kernel(ctx.audio_layout)
    final = KC(raw, ctx.driver_work)
    k = final.k
    expected = (set(before.kexts) - set(OLD)) | set(NEW)
    if "kc.n66_wlan" in ids:
        expected.add(wlan.NATIVE)
    if set(k.kexts) != expected or linker.header_slots(k):
        raise ValueError("音频栈或预留头数量不符")
    verify_header_chain(k, NEW)
    for name in (*NEW, PREFIX + "AppleEmbeddedMikeyBus"):
        linker.check_libraries(final, k.kexts[name])
        for seg in k.ksegments(name):
            if not seg["vs"]:
                continue
            host, = [s for s in k.segs if s["vm"] <= seg["vm"] and
                     seg["vm"] + seg["vs"] <= s["vm"] + s["fs"]]
            if host["prot"] != seg["prot"]:
                raise ValueError(f"{name} 段权限不符：{seg['name']}")
    # 基带、显示、触控等已装驱动不得被后续链接改动。HID 只接受五处核对过的转发。
    for start, end, owner in before.claims():
        if owner.split("/")[0] in OLD:
            continue
        prev = before.read(start, end - start)
        now = k.read(start, end - start)
        if prev == now:
            continue
        if owner != HID + "/__TEXT_EXEC":
            raise ValueError(f"音频链接改动了 {owner}")
        changed = {start + i for i in range(0, len(prev), 4) if prev[i:i+4] != now[i:i+4]}
        if changed != {pc for pc, *_ in HID_SITES}:
            raise ValueError("HID 转发点不符")
    tree = parse((ctx.driver_work / "DeviceTree.raw").read_bytes())["device-tree"]
    amp = k.kexts[AMP]["IOKitPersonalities"]["AppleCS35L19Audio"]
    for key, control, data, chip, enabled in (
            ("audio-speaker", "i2c1", "mca2", "cs35l19", audio),
            ("audio-actuator", "i2c1", "mca1", "cs35l19", vibration),
            ("audio-codec", "spi1", "mca0", "cs42l71", audio)):
        node = properties(tree, f"arm-io/{control}/{key}")
        stream = properties(tree, f"arm-io/{data}/{key}")
        if ("audio-control," + chip not in compatibles(node)
                or "audio-data," + chip not in compatibles(stream)):
            raise ValueError(f"{key} 的控制或数据节点不符")
        entry = k.kexts[CODEC].get("IOKitPersonalities", {}).get("AppleCS42L71Audio", {}) if chip == "cs42l71" else amp
        if bool(set(entry.get("IONameMatch", ())) & {key, *compatibles(node)}) != enabled:
            raise ValueError(f"{key} 的驱动匹配与选项不符")
