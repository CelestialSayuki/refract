"""系统记录（core/slots.py）的读写。只改本机记录；设备操作由 commands 交给 refract.py。"""
import functools
import os
import threading

from core import target

# discover() 会清空并重填全局注册表，两个请求并发会把两个版本的补丁混在一起
_discover_lock = threading.Lock()


def features(name):
    """目标的默认 feature、全部 feature、关不掉的那个、系统设置 {键: 默认值}、越狱方式。"""
    from core import patch
    from core.context import load_target
    from core.jailbreak_mode import metadata
    t = load_target(name)
    with _discover_lock:
        available = {cls.feature for cls in patch.discover(t) if patch.fits(cls, t)}
    fixed = target.fixed_feature(t["features"])
    available = sorted(available if fixed == "core" else {fixed})
    return {"fixed": fixed, "sel": sorted(t.get("features", [])), "all": available, "settings": settings(name),
            "jailbreak": metadata(t)}


_features_once = functools.cache(features)      # 系统列表反复刷新，补丁清单只扫一次


def feature_count(name, chosen):
    """“开了几个/共几个”；rootless / rootful 由越狱方式决定，不算。"""
    d = _features_once(name)
    layout = set(d["jailbreak"]["layout_features"])
    chosen, names = set(chosen) - layout, {*d["all"], *d["sel"]} - layout
    return f"{len(chosen)}/{len(names | chosen)}"


def settings(name):
    from core import bootlogo, patch
    from core.context import load_target
    with _discover_lock:
        declared = patch.declared_settings(load_target(name))
    return dict(sorted({**{key: default for key, (default, _) in declared.items()}, **bootlogo.SETTINGS}.items()))


def _check_settings(version, changes):
    """键必须是补丁声明过的，类型和默认值一致；None 表示回到默认值。"""
    from core import slots
    table = settings(slots.VERSION_TARGETS[version])
    for key, value in changes.items():
        if key not in table:
            raise ValueError(f"不认识的设置 {key}")
        if value is not None and type(value) is not type(table[key]):
            raise ValueError(f"{key} 的值类型不对：{value!r}")


def identified_now():
    """只信当前这次 USB 连接上的分区识别结果。"""
    from core import slots
    from core.slots_cli import state_path
    return slots.current_identification(slots.load_state(state_path())) is not None


def _slice_os(row, volume, state, versions):
    """分区上是哪个系统：先看读到的内容，再看记录。"""
    from core import slots
    owner = (row["content"] or "").rpartition(" ")[0] or volume.get("marker") or row["system"] or ""
    version = volume.get("version") or state["systems"].get(owner, {}).get("version") or owner.partition("-")[0]
    if version == slots.NATIVE:
        return slots.NATIVE_OS
    info = versions.get(version)
    return f"{info['label'].split()[0]} {info['os_version']}" if info else ""


def systems_payload():
    from core import slots
    from core.context import load_target
    from core.slots_cli import donor_ready, state_path
    state = slots.load_state(state_path())
    identified = slots.current_identification(state)
    by_index = None if identified is None else {int(k): v for k, v in identified.items()}
    fresh = slots.drop_drafts(state)        # 新建时会作废的记录不占名字和分区
    versions = {}
    for version, name in slots.VERSION_TARGETS.items():
        t = load_target(name)
        versions[version] = {"target": name, "os_version": t.get("os_version", ""),
                             "label": slots.os_label(version), "default_name": slots.default_name(fresh, version),
                             "placement": slots.default_placement(version),
                             "dp": t.get("data_protection", "encrypted"),
                             "dp_modes": t.get("data_protection_modes", ["encrypted"]),
                             "bootargs": t.get("bootargs", ""),
                             "experimental": bool(t.get("experimental"))}
    systems = {}
    for sid, record in state["systems"].items():
        install_status, status, note = slots.installation_status(state, sid, by_index)
        systems[sid] = {**record, "target": slots.VERSION_TARGETS[record["version"]],
                        "os_version": versions[record["version"]]["os_version"],
                        "on_device": bool(slots.slices_on_device(state, sid)),
                        "installed": install_status == "installed", "install_status": install_status,
                        "feature_count": feature_count(slots.VERSION_TARGETS[record["version"]],
                                                       record["config"]["features"]),
                        "bootable": record["installed"] and status != "mismatch",
                        "pair": {"status": status, "note": note}}
    device_id = state.get("device_id")
    s1, native = str(slots.ORIGINAL_SLICES[0]), slots.purpose(slots.NATIVE, "Sys")
    return {
        "device_id": device_id,
        "donor_ready": donor_ready(state),
        "llb_dfu_blocked": bool(target.device(target.current()).get("llb_dfu_blocked")),
        "llb_backup": bool(device_id) and os.path.exists(
            os.path.join(target.generation_dir(), "llb", device_id, "llb.img4")),
        "session_identified": identified is not None,
        "identified": identified or {},
        "space": state.get("space") if identified else None,
        # 原机系统还在 s1 上才有；经 DFU 启动目前只做了 iOS 12（core/boot12）
        "native": {"id": slots.NATIVE, "name": slots.NATIVE_OS,
                   "slices": "/".join(f"s{n}" for n in slots.ORIGINAL_SLICES[:2]), "bootable": slots.NATIVE == "12"}
        if slots.content_of(state, slots.ORIGINAL_SLICES[0]) == native else None,
        "overwrite_owner": slots.overwrite_owner(fresh),
        # s1 上还是原机系统（或没识别过）：没有 donor 快照也能覆盖，第一次写盘时自动抓
        "s1_native": state.get("content", {}).get(s1, native) == native,
        "systems": systems,
        "slices": [{**row, "os": _slice_os(row, (identified or {}).get(str(row["slice"])) or {}, state, versions),
                    "data_of": (row["content"] or "").endswith(" Data") and slots.owner_of(row["content"]).partition("-")[0]}
                   for row in slots.slice_table(state, identified)],
        "reserved": list(slots.reserved_slices(state)),
        "free": slots.free_slices(fresh, identified, 6) if identified else [],
        "reusable": slots.reusable_slices(fresh) if identified else [],
        "versions": versions,
    }


def new(body):
    """新建系统记录；分区必须基于这次连接里读到的设备分区。"""
    from core import slots
    from core.slots_cli import state_path
    if not identified_now():
        raise ValueError("先读取设备分区")
    version = str(body.get("version", ""))
    config = {**slots.default_config(version), **(body.get("config") or {})}
    _check_settings(version, config.get("settings") or {})
    created = {}

    def apply(state):
        state, created["id"] = slots.new_system(slots.drop_drafts(state), version, int(body["system"]), int(body["data"]), config,
                                                name=body.get("name") or None, replaces=body.get("replaces"))
        return state
    slots.mutate(state_path(), apply)
    return {"ok": True, "id": created["id"]}


def update(body):
    """改系统：未装时可改分区和名称；配置和系统设置随时可改。"""
    from core import slots
    from core.slots_cli import state_path
    sid, changes = body.get("id", ""), body.get("settings") or {}
    if changes:
        _check_settings(slots.get_system(slots.load_state(state_path()), sid)["version"], changes)

    def apply(state):
        if "system" in body and "data" in body:
            if slots.current_identification(state) is None:
                raise slots.SlotError("先读取设备分区")
            state = slots.set_slices(state, sid, int(body["system"]), int(body["data"]), body.get("replaces"))
        if body.get("config"):
            state = slots.set_config(state, sid, body["config"])
        if changes:
            state = slots.set_settings(state, sid, changes)
        if "name" in body:
            if slots.may_be_on_device(state, sid):
                raise slots.SlotError("设备上已有它的卷，到「系统与分区」里改名（会进 ramdisk 一起改卷名）")
            state = slots.set_name(state, sid, body["name"])
        return state
    slots.mutate(state_path(), apply)
    return {"ok": True}
