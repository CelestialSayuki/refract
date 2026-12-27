# -*- coding: utf-8 -*-
"""A7 的 iOS 13 DeviceTree：原机 12.5.8 的设备树 + iOS 13 必需的 /chosen 属性 + J97 13.7 的 /filesystems。

iOS 12 的 A7 设备树没有 /filesystems 与 /osenvironments（根卷靠 boot-args），iOS 13 的 mount 按这张卷表找卷，
所以从 J97（iPad mini 4 蜂窝版）搬过来，System/Data 的 role 与新系统卷的超级块对齐；设备没有单独的基带卷时去掉 Baseband-Data。
"""
from core.patch import Patch
from core.tools import run
from patches.lib.devicetree import add_prop, find_node_by_path, load_jsonc

CHOSEN = (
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
)


class DtBase(Patch):
    id = "dt.base"
    layer = "dt"
    role = "base"
    feature = "core"
    scope = "version"
    note = "J72 原机设备树 + iOS 13 的 /chosen 与 J97 的 /filesystems"

    def apply(self, ctx, art=None):
        import json
        # 卷表搬运与 role 改写沿用 A8 的实现（System=1、Data=64，Baseband-Data 看设备有没有这个卷）
        from patches.shared.impl.dt.boot_volumes import bind_tree
        from patches.shared.impl.dt.dt_patch import port_filesystems
        tree = load_jsonc(ctx.donor("native_dt"))
        root = tree["device-tree"]
        chosen = find_node_by_path(root, ["chosen"])
        for name, value, length, disp in CHOSEN:
            add_prop(chosen, name, value, length, disp)
        port_filesystems(tree, ctx.donor("j97_dt"), bool(ctx.t["slices"].get("baseband")))
        bind_tree(tree, ctx.t["mounts"]["system_b"], ctx.t["mounts"]["data_b"])
        sep_nub = find_node_by_path(tree["device-tree"], ["arm-io", "sep", "iop-sep-nub"])
        if sep_nub is not None:
            add_prop(sep_nub, "rom-panic-bytes", 0, 4, 1)
        jsonc, binary = ctx.wk("DeviceTree.j72.jsonc"), ctx.wk("DeviceTree.native.bin")
        with open(jsonc, "w", encoding="utf-8") as out:
            json.dump(tree, out, indent=2, ensure_ascii=False)
        run([ctx.tool("devicetree-repack"), jsonc, binary])
        return binary
