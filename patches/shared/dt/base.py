"""原机 12 的设备树 + 新系统的 /chosen 属性和卷表（13～17 共用）。

12 的 A7、A8 设备树没有 /filesystems 与 /osenvironments（根卷靠 boot-args），13 起的 mount 按这张卷表找卷，
从清单 derived 的 fstab_dt（同系统的一台设备）搬过来。原机 iBoot 不会填新的 /chosen 属性，在树里写死。
"""
from core import log
from core.patch import Patch
from patches.lib.devicetree import add_prop, collect_phandles, find_node_by_path, find_top_node, load_jsonc, props, write

# 卷表里的角色；系统只拿它分辨 System / Data，卷本身带不带角色见 rootfs.set_roles
ROLES = {"System": 1, "Data": 64}
PORTED = ("filesystems", "osenvironments")
CHOSEN = (
    ("amfi-allows-trust-cache-load", 0, 4),
    ("amfi-only-platform-code", 0, 4),
    ("disable-accessory-firmware", 0, 4),
    ("disable-av-content-protection", 0, 4),
    ("disable-transport-rm", 0, 4),
    ("display-boot-rotation", 0, 4),
    ("ephemeral-storage", 0, 4),
    ("max-env-partition", 0, 4),
    ("max-env-var-data-size", 0, 4),
    ("max-env-var-name-size", 0, 4),
    ("osenvironment", "", 32),
    ("protected-data-access", 1, 4),
    ("sepfw-load-at-boot", 1, 4),
    ("use-recovery-securityd", 0, 4),
)


def shift_phandles(node, by):
    for item in node:
        if isinstance(item, list):
            shift_phandles(item, by)
        elif item.get("name") == "AAPL,phandle":
            item["value"] += by


def port_filesystems(root, donor, baseband_volume, preboot_volume=False):
    """搬卷表：System / Data 的角色和本机卷对齐，去掉没有的卷。baseband_volume：设备有没有单独的 Baseband-Data
    （launchd 把它挂到 /private/var/wireless/baseband_data，没有这个卷却留着条目会挂到不存在的卷）。
    preboot_volume：系统有没有自己的 Preboot 卷（dyld 和 mount 都照这一条把它挂到 /private/preboot）。"""
    taken, ported = [], []
    collect_phandles(root, taken)
    nodes = [find_top_node(donor, name) for name in PORTED]
    if None in nodes:
        log.die("卷表来源的设备树没有 " + " / ".join(PORTED))
    for node in nodes:
        collect_phandles(node, ported)
    if ported and min(ported) <= max(taken, default=0):         # 没有别的节点引用它们，整体顺移到原机编号之后
        for node in nodes:
            shift_phandles(node, max(taken) + 1 - min(ported))
    root += nodes
    fstab = find_node_by_path(root, ["filesystems", "fstab"])
    keep = {*ROLES, *(["Baseband-Data"] if baseband_volume else []), *(["Preboot"] if preboot_volume else [])}
    for entry in [e for e in fstab if isinstance(e, list)]:
        name = props(entry).get("vol.fs_name")
        if name not in keep:
            fstab.remove(entry)
        elif name in ROLES and "vol.fs_role" in props(entry):
            next(p for p in entry if isinstance(p, dict) and p["name"] == "vol.fs_role")["value"] = ROLES[name]


class Base(Patch):
    id = "dt.base"
    layer = "dt"
    role = "base"
    note = "原机设备树 + 新系统的 /chosen 属性与卷表"

    def apply(self, ctx, art=None):
        document = load_jsonc(ctx.native_firmware("DeviceTree.jsonc"))
        root = document["device-tree"]
        for prop in CHOSEN:
            add_prop(find_node_by_path(root, ["chosen"]), *prop)
        port_filesystems(root, load_jsonc(ctx.donor("fstab_dt"))["device-tree"], bool(ctx.t["slices"].get("baseband")),
                         "preboot" in ctx.t["mounts"])
        add_prop(find_node_by_path(root, ["arm-io", "sep", "iop-sep-nub"]), "rom-panic-bytes", 0, 4)
        return write(ctx, document, "DeviceTree.raw")
