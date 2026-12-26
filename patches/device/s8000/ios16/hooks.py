"""N66AP 在 Refract 的系统写入与内核构建阶段使用的钩子。"""
import re

from core import log
from core.apfs import Apfs, UUID_OFF


def before_volume_changes(ctx, present, keep):
    """先核对原机卷和目标保护模式，不能先删卷再判断是否支持。"""
    from patches.device.n66.ios16.boot_history import check_data, native_layout, validate_data_mode, validate_target

    apfs = Apfs(ctx)
    native_layout(apfs, present.values())
    slot = ctx.slot
    if any(i in ctx.t["slices"].values() for i in (slot["system"], slot["data"])):
        log.die("拒绝占用 N66 原机分区")
    for kind in ("system", "data"):
        if slot[kind] in present:
            validate_target(apfs, slot, kind, present[slot[kind]][2])
    data = present.get(slot["data"])
    protected = ctx.t["data_protection"] == "encrypted"
    if data:
        validate_data_mode(ctx, apfs, data[2])
        if not keep:
            log.die("N66 不自动删除已有 Data。保留原数据重装 System 请指定 --keep-data")
        check_data(ctx.ssh, slot["data"], slot["id"], protected=protected)
    elif keep or slot["system"] in present:
        log.die("找不到对应的 Data，保留现有 System，不自动重建密钥包")
    else:
        log.warn("新 Data 在收尾前需要独立的 systembag。")
        if protected:
            ctx.ssh.verify_ramdisk()
            ctx.ssh.require_data_sep()


def data_created(ctx, index, uuid):
    """新卷凭据只属于本次实际新建的 Data，不从目录是否存在推断。"""
    if (index != ctx.slot["data"] or not isinstance(uuid, str)
            or not re.fullmatch("[0-9a-f]{32}", uuid) or not int(uuid, 16)):
        log.die("新 Data 卷身份无效，停止初始化")
    ctx.n66_new_data = uuid


def restore_layout(ctx, layout):
    ctx.n66_new_data = None
    if (layout.get("slot_id") == ctx.slot["id"] and
            layout.get("data_protection") == ctx.t["data_protection"]):
        uuid = layout.get("new_data_uuid")
        if uuid is not None:
            data_created(ctx, ctx.slot["data"], uuid)


def volumes_selected(ctx, system, data):
    from patches.device.n66.ios16.boot_history import validate_data_mode, validate_target

    apfs = Apfs(ctx)
    for kind, volume in (("system", system), ("data", data)):
        validate_target(apfs, ctx.slot, kind, volume[2])
    validate_data_mode(ctx, apfs, data[2])
    uuid = data[2][UUID_OFF:UUID_OFF + 16].hex()
    if getattr(ctx, "n66_new_data", None) not in (None, uuid):
        log.die("Data 卷已更换，不能沿用旧卷的初始化记录")
    ctx.n66_selected_data = uuid


def save_layout(ctx, layout):
    layout.update(slot_id=ctx.slot["id"], data_protection=ctx.t["data_protection"])
    if getattr(ctx, "n66_new_data", None):
        layout["new_data_uuid"] = ctx.n66_new_data


def before_rootfs_changes(ctx):
    """写 System 前核对卷身份。新卷可将首次密钥包检查推迟到收尾。"""
    from patches.device.n66.ios16.boot_history import _readonly_data
    from .impl.rootfs.independent import validate_data

    protected = ctx.t["data_protection"] == "encrypted"
    if protected:
        ctx.ssh.require_data_sep()
    with _readonly_data(ctx.ssh, ctx.slot["data"], protected=protected):
        validate_data(ctx, allow_new=True, consume=False)


def before_patch_selection(ctx):
    """N66 的原机 WLAN 走 IOKit。显式选择 DriverKit 时保留旧启动包布局。"""
    t = ctx.t
    mode = [s for s in t["bootargs"].split() if s.startswith("wlan.dk=")]
    if mode not in ([], ["wlan.dk=0"], ["wlan.dk=1"]):
        log.die("wlan.dk 只能指定一次，取值为 0 或 1")
    step = "kc.n66_wlan"
    if step in t.get("exclude", ()):
        return
    if mode == ["wlan.dk=1"]:
        t["exclude"] = [*t.get("exclude", ()), step]
        return
    picks = t.get("kc_patches")
    enabled = step in picks if picks is not None else "wifi" in t["features"] or step in t.get("patches", ())
    if enabled and not mode:
        t["bootargs"] = (t["bootargs"] + " wlan.dk=0").strip()


def before_stage(ctx, stage):
    if stage in ("install", "all", "rootfs") or (
            stage == "patch-rootfs" and not hasattr(ctx, "n66_boot_files")):
        from .impl.rootfs.images import prepare_images
        prepare_images(ctx)


def before_system_write(ctx):
    """只绑定本次 N66 安装的两个步骤。单独收尾不触发 KC 构建。"""
    for step in ctx.patch_plan["rootfs"]:
        if step.id == "rootfs.n66_kernelcache":
            step.resolve_kernel = ctx.final_kernel
        elif step.id == "rootfs.finish":
            step.kernel_path = ctx.wk("kc.lzss")


def before_ramdisk_boot(ctx, rd):
    """仍能读取目标 Data 时，先核对启动所需文件，避免再次进入 Recovery。"""
    if not ctx.slot or ctx.t["device"]["id"] != "n66":
        return
    from core import slots
    from core.apfs import Apfs
    from core.slots_cli import state_path
    from patches.device.n66.ios16.boot_history import checked_pair, check_data

    rd.verify_ramdisk()
    state = slots.load_state(state_path())
    sid = ctx.slot["id"]
    record = state["systems"].get(sid)
    if not state.get("device_id") or rd.read_ecid_ramdisk() != state["device_id"]:
        log.die("未能确认 N66 设备身份，保留 ramdisk")
    if (not record or any(record[k] != ctx.slot[k] for k in ("version", "system", "data", "names"))
            or record.get("config", {}).get("data_protection") != ctx.t.get("data_protection")):
        log.die("系统记录已变化，保留 ramdisk")
    checked_pair(ctx, Apfs(ctx))
    check_data(rd, ctx.slot["data"], sid, protected=ctx.t.get("data_protection") == "encrypted")


def kernel_built(ctx, raw):
    from .impl.kc.drivers import verify
    try:
        ids = {p.id for p in ctx.patch_plan["kc"]}
        before_wlan = ctx.wlan_input if "kc.n66_wlan" in ids else raw
        sound = bool(ids & {"kc.n66_audio", "kc.n66_vibration"})
        if "kc.n66_baseband" in ids:
            from patches.device.n66.ios16.impl.kc import baseband
            verify(ctx, ctx.baseband_input)
            baseband.verify(ctx, raw)
        else:
            verify(ctx, ctx.audio_input if sound else before_wlan)
        if sound:
            from patches.device.n66.ios16.impl.kc import audio
            audio.verify(ctx, raw)
        if "kc.n66_wlan" in ids:
            from patches.device.n66.ios16.impl.kc import wlan
            wlan.verify(before_wlan, raw, reserved=sound or "kc.n66_baseband" in ids)
        if "kc.n66_sep_credential" in ids:
            from patches.device.n66.ios16.impl.kc import sep_credential
            sep_credential.verify(raw)
    except (KeyError, ValueError) as exc:
        log.die(f"N66AP 驱动检查失败：{exc}")


def bind_root_name(ctx, path):
    from pathlib import Path
    from patches.device.s8000.impl.dt.boot_volumes import align_root_name, expected_paths
    try:
        source = Path(path)
        updated = align_root_name(source.read_bytes(), ctx.t)
        source.write_bytes(updated)
        ctx.patch_reports["root-matching"] = expected_paths(ctx.t)["System"].removeprefix("/dev/")
    except (KeyError, ValueError) as exc:
        log.die(f"N66AP 根卷核对失败：{exc}")
