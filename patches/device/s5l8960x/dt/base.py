"""J72 在 14～17 用的设备树：原机 12.5.8 的树 + 新内核要的属性 + J97 的卷表。

    python3 -m patches.device.s5l8960x.dt.base <14|15|16|17> <原机树 jsonc> <J97 树 jsonc> <输出目录>

12.5.8 的 iBoot 不会填 13 以后才有的 /chosen 属性，所以在树里写死；写哪些照 N56 在同一批内核上实机跑通的做法（shared/dt/platform.py）。
"""
import argparse
import codecs
import json
import struct
from pathlib import Path

from core.patch import Patch
from core.tools import run
from patches.device.s5l8960x.ios13.dt.base import CHOSEN
from patches.shared.dt.platform import SEP_ROM_PANIC_BYTES
from patches.shared.dt.boot_volumes import bind_tree
from patches.shared.dt.dt_patch import port_filesystems
from patches.lib.devicetree import add_prop, find_node_by_path, load_jsonc, props

ROOT = Path(__file__).resolve().parents[4]


def _bytes(value):
    return codecs.escape_decode(value.replace("\\\\", "\\").encode("latin1"))[0]


def _hex(raw):
    return "".join(f"\\x{b:02x}" for b in raw)


def _compatible(node, names):
    value = "".join(n + "\0" for n in names)
    add_prop(node, "compatible", value, len(value), 4 if len(names) > 1 else 3)


def configure(tree, version, memory):
    root = tree["device-tree"]
    find = lambda *path: find_node_by_path(root, list(path))
    chosen = find("chosen")
    for prop in CHOSEN:
        add_prop(chosen, *prop)
    add_prop(chosen, "dram-base", memory["base"], 8, 1)
    add_prop(chosen, "dram-size", memory["size"], 8, 1)
    size = next(p["length"] for p in chosen if isinstance(p, dict) and p["name"] == "nvram-proxy-data")
    add_prop(chosen, "nvram-total-size", size, 4, 1)
    if version >= 15:                                       # 没有它，xnu 不装 NVRAM 处理对象，随后空指针
        add_prop(chosen, "nvram-bank-size", size, 4, 1)
    if version >= 16:
        add_prop(chosen, "nvram-bank-count", 1, 4, 1)
        add_prop(chosen, "nvram-current-bank", 0, 4, 1)
    # 15 起 SEPManager 要求大于 0；48 是 J96 的值，A7 的 SEPROM 是否写这么多没验证
    add_prop(find("arm-io", "sep", "iop-sep-nub"), "rom-panic-bytes", SEP_ROM_PANIC_BYTES if version >= 15 else 0, 4, 1)

    add_prop(find("arm-io", "gpio"), "role", "AP", 3, 3)
    for node in find("arm-io"):
        if not isinstance(node, list):
            continue
        own = props(node)
        for signal in ("iic_sda", "iic_scl"):
            if f"function-{signal}" in own:
                add_prop(node, f"gpio-{signal}", _hex(_bytes(own[f"function-{signal}"])[8:16] + b"AP\0\0"), 12, 0)
    mapper = find("arm-io", "dart-jpeg", "mapper-jpeg")
    dead = props(mapper)["dead-mappings"]                   # 32 位的（地址, 长度）→ 64 位
    add_prop(mapper, "dead-mappings", _hex(struct.pack("<QQ", dead & 0xffffffff, dead >> 32)), 16, 6)

    # 14 起 IOAccessoryManager 只按 iap,uart 认；OHCI 只剩 T7000 的名字（寄存器相同）
    _compatible(find("arm-io", "uart6", "iap"), ["iap,uart"])
    ohci = next(n for n in _walk(root) if "usb-ohci,s5l8960x" in str(props(n).get("compatible", "")))
    _compatible(ohci, ["usb-ohci,s5l8960x", "usb-ohci,t7000"])


def _walk(node):
    yield node
    for child in node:
        if isinstance(child, list):
            yield from _walk(child)


def build(version, native, donor, jsonc, binary, repack, memory, baseband_volume):
    tree = load_jsonc(native)
    port_filesystems(tree, donor, baseband_volume)
    configure(tree, version, memory)
    Path(jsonc).write_text(json.dumps(tree, ensure_ascii=False, indent=2) + "\n")
    run([str(repack), str(jsonc), str(binary)])
    return str(binary)


class DeviceTree(Patch):
    id = "dt.base"
    layer = "dt"
    role = "base"
    versions = ("ios14", "ios15", "ios16", "ios17")
    note = "原机设备树 + 新内核要的属性 + J97 的卷表"

    def apply(self, ctx, art=None):
        binary = build(int(ctx.t["version"][3:]), ctx.donor("native_dt"), ctx.donor("j97_dt"), ctx.wk("DeviceTree.jsonc"), ctx.wk("DeviceTree.raw"),
                     ctx.tool("devicetree-repack"), ctx.t["device"]["memory"], bool(ctx.t["slices"].get("baseband")))
        # J97 的卷表不带卷号，内核按 vol.fs_spec 挂 System / Data（原机系统和新装的角色相同，按角色找会挂错卷）
        jsonc, mounts = Path(ctx.wk("DeviceTree.jsonc")), ctx.t["mounts"]
        tree = load_jsonc(jsonc)
        bind_tree(tree, mounts["system_b"], mounts["data_b"])
        for entry in find_node_by_path(tree["device-tree"], ["filesystems", "fstab"]):
            spec = props(entry).get("vol.fs_spec") if isinstance(entry, list) else None
            if spec:
                spec = spec.replace("disk0s1s", ctx.t.get("root_device", "disk0s1s"))          # 16 起卷名是 disk1sN
                add_prop(entry, "vol.fs_spec", spec, len(spec) + 1, 3)
        jsonc.write_text(json.dumps(tree, ensure_ascii=False, indent=2) + "\n")
        run([ctx.tool("devicetree-repack"), str(jsonc), binary])
        return binary


if __name__ == "__main__":
    from devices.j72 import DEVICE
    p = argparse.ArgumentParser()
    p.add_argument("version", type=int)
    p.add_argument("native")
    p.add_argument("donor")
    p.add_argument("out", type=Path)
    a = p.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    print(build(a.version, a.native, a.donor, a.out / "DeviceTree.jsonc", a.out / "DeviceTree.raw",
                ROOT / "tools/devicetree-parse/devicetree-repack", DEVICE["memory"], "baseband" in DEVICE["slices"]))
