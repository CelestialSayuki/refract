#!/usr/bin/env python3
"""Build an N56 DeviceTree from its native tree and the target donor nodes."""

import copy
import json
import sys
import subprocess
from pathlib import Path

from core import firmware
from patches.shared.dt.boot_volumes import bind_tree
from patches.lib.model import device_model, hw
from patches.lib.devicetree import add_prop, collect_phandles, find_node_by_path, find_top_node, load_jsonc

# ---- role configuration (must match on-disk APFS volume roles) -------------
# Stock iOS 13 values; s4/s5 superblocks are patched to match (see docstring).
SYSTEM_VOL_ROLE = 1
DATA_VOL_ROLE = 64

# Nodes ported wholesale from the N66AP iOS 13 donor.
PORTED_TOP_NODES = ["filesystems", "osenvironments"]


def shift_phandles(node, by):
    for item in node:
        if isinstance(item, list):
            shift_phandles(item, by)
        elif item.get("name") == "AAPL,phandle":
            item["value"] += by


def port_filesystems(tree: dict, donor_path, baseband_volume=True, renumber=False):
    """Port /filesystems + /osenvironments from the N66AP iOS 13 donor into the
    already-patched base tree (in place) and adjust vol.fs_role entries to
    match this device's on-disk roles."""
    donor_tree = load_jsonc(donor_path)
    base_root = tree["device-tree"]
    donor_root = donor_tree["device-tree"]

    # --- phandle collision check -------------------------------------------
    # Only the phandles *inside the ported nodes* need to be collision-free;
    # the donor DT as a whole obviously reuses low numbers internally.
    base_ph, ported_ph = [], []
    collect_phandles(base_root, base_ph)
    for name in PORTED_TOP_NODES:
        donor_node = find_top_node(donor_root, name)
        if donor_node is not None:
            collect_phandles(donor_node, ported_ph)
    base_max = max(base_ph) if base_ph else 0
    if renumber and ported_ph and min(ported_ph) <= base_max:            # 没有别的节点引用它们，整体顺移到原机编号之后
        shift = base_max + 1 - min(ported_ph)
        for name in PORTED_TOP_NODES:
            shift_phandles(find_top_node(donor_root, name), shift)
        ported_ph = [x + shift for x in ported_ph]
    ported_min = min(ported_ph) if ported_ph else 0
    ported_max = max(ported_ph) if ported_ph else 0
    if ported_ph and ported_min <= base_max:
        sys.exit(
            f"ERROR: phandle collision (base max={base_max}, ported range="
            f"{ported_min}..{ported_max}). Renumber the ported nodes before repacking."
        )

    # --- port nodes ---------------------------------------------------------
    for name in PORTED_TOP_NODES:
        donor_node = find_top_node(donor_root, name)
        if donor_node is None:
            sys.exit(f"ERROR: donor DT has no top-level '{name}' node")
        if find_top_node(base_root, name) is not None:
            continue
        base_root.append(copy.deepcopy(donor_node))

    # --- adjust fstab roles --------------------------------------------------
    fstab = find_node_by_path(base_root, ["filesystems", "fstab"])
    if fstab is None:
        sys.exit("ERROR: /filesystems/fstab not found after port")

    for entry in fstab:
        if not isinstance(entry, list):
            continue
        props = {p["name"]: p for p in entry if isinstance(p, dict)}
        vol_name = props.get("vol.fs_name", {}).get("value")
        role_prop = props.get("vol.fs_role")
        if vol_name == "System" and role_prop:
            role_prop["value"] = SYSTEM_VOL_ROLE
        elif vol_name == "Data" and role_prop:
            role_prop["value"] = DATA_VOL_ROLE

    # Drop entries for volumes this container doesn't have (xART 0x100,
    # Update 0xC0).  Baseband-Data (role 0x80) is kept only when the device has
    # that volume: launchd mounts it at /private/var/wireless/baseband_data.
    # Without it a mount entry would point at a volume that does not exist.
    keep = {"System", "Data"} | ({"Baseband-Data"} if baseband_volume else set())
    for entry in [e for e in fstab if isinstance(e, list)]:
        props = {p["name"]: p for p in entry if isinstance(p, dict)}
        vol_name = props.get("vol.fs_name", {}).get("value")
        if vol_name not in keep:
            fstab.remove(entry)


def build_native(ctx, donor=None, renumber=False, volumes=None):
    """13–16 的 dt.base：原机设备树 + donor（省略时是用户态那台 iPhone）的文件系统节点。返回产物路径。
    volumes：(System, Data) 卷号，直接写进卷表；14 起由 dt.boot_volumes 写。"""
    base = ctx.native_firmware("DeviceTree.jsonc")
    if donor is None:
        phone = ctx.t["userland"]
        donor = firmware.get(f"{phone}-{ctx.t['source_profiles'][phone]['build']}/DeviceTree.jsonc")
    output = Path(ctx.wk("DeviceTree.raw"))
    patch_native(Path(base), Path(donor), Path(ctx.wk("DeviceTree.jsonc")), output, ctx.tool("devicetree-repack"),
                 model=device_model(ctx), baseband_volume=bool(ctx.t["slices"].get("baseband")), renumber=renumber, volumes=volumes)
    return str(output)


def patch_native(base_path, donor_path, out_json, out_binary, repack,
                 model, baseband_volume=True, renumber=False, volumes=None):
    tree = load_jsonc(base_path)
    root = tree["device-tree"]

    # 1. Patch /chosen with iOS 13 required properties
    #    (list verified against real j96ap/n66ap iOS 13 DTs)
    chosen = find_node_by_path(root, ["chosen"])
    if chosen is None:
        sys.exit("ERROR: /chosen not found!")

    chosen_props = [
        ("amfi-allows-trust-cache-load", 0, 4, 1),
        ("amfi-only-platform-code", 0, 4, 1),
        ("disable-accessory-firmware", 0, 4, 1),
        ("disable-av-content-protection", 0, 4, 1),
        ("disable-transport-rm", 0, 4, 1),
        ("display-boot-rotation", 0, 4, 1),
        ("ephemeral-storage", 0, 4, 1),
        ("max-env-partition", 0, 4, 1),
        ("max-env-var-data-size", 0, 4, 1),
        ("max-env-var-name-size", 0, 4, 1),
        ("osenvironment", "", 32, 3),
        ("protected-data-access", 1, 4, 1),
        ("sepfw-load-at-boot", 1, 4, 1),
        ("use-recovery-securityd", 0, 4, 1),
    ]

    for name, val, length, disp in chosen_props:
        add_prop(chosen, name, val, length, disp)

    # NOTE: boot volume selection (disk0s1s4) is done at the iBoot level via
    # the boot-arg `rd=disk0s1s4` in the patched iBEC — NOT via DeviceTree.
    # Real iOS 13 DeviceTrees carry no boot-partition property in /chosen.

    # 2. Port /filesystems (DT fstab) + /osenvironments from N66AP iOS 13
    port_filesystems(tree, donor_path, baseband_volume, renumber)
    if volumes:
        bind_tree(tree, *volumes)
    root = tree["device-tree"]

    # 3. Patch /arm-io/sep/iop-sep-nub
    sep_nub = find_node_by_path(root, ["arm-io", "sep", "iop-sep-nub"])
    if sep_nub:
        add_prop(sep_nub, "rom-panic-bytes", 0, 4, 1)

    # 4. Patch touch compatibility alias
    #    N56（6 Plus）：首项 multi-touch,n56（N56 personality 匹配它），j96 作 fallback。
    #    N61（iPhone 6）：原生 DT 本来就是 multi-touch,n61，而 N61 的 personality
    #      （AppleMultitouchSPI - C1,N61）匹配的正是它。写死 n56/j96 会让 personality
    #      匹配不上 → 触控驱动不启动（触摸完全没反应）。
    touch_node = find_node_by_path(root, ["arm-io", "spi2", "multi-touch"])
    if touch_node:
        compatible = "".join(name + "\x00" for name in (hw(model)["touch"], hw(model).get("touch_fallback")) if name)
        add_prop(touch_node, "compatible", compatible, len(compatible), 4)

    # 5. Adapt the N56 Stockholm GPIO schema to the iOS 13 NFC driver.
    stockholm = find_node_by_path(root, ["arm-io", "uart3", "stockholm"])
    if stockholm:
        enable = next(
            (item for item in stockholm
             if isinstance(item, dict) and item.get("name") == "function-enable"),
            None,
        )
        if enable:
            add_prop(stockholm, "function-enable-gpio", enable["value"],
                     enable["length"], enable["disp"])
        required = (
            "support_wake_stockholm\x00"
            "support_venable\x00"
            "support_download_request\x00"
        )
        add_prop(stockholm, "required-gpios", required, len(required), 4)

    # 6. Save output
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(tree, f, indent=2, ensure_ascii=False)

    # 7. Repack to binary
    subprocess.run([repack, out_json, out_binary], check=True)
