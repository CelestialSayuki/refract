"""12 的 iBoot 不会填、14 起内核要的设备树属性：内存范围、NVRAM、GPIO、JPEG DART。"""
import struct

from patches.lib.devicetree import DeviceTreeStep, add_prop, decode, encode, find_node_by_path, props


def configure(root, memory):
    find = lambda *path: find_node_by_path(root, list(path))
    chosen = find("chosen")
    nvram = next(p["length"] for p in chosen if isinstance(p, dict) and p["name"] == "nvram-proxy-data")
    add_prop(chosen, "dram-base", memory["base"], 8, 1)
    add_prop(chosen, "dram-size", memory["size"], 8, 1)
    add_prop(chosen, "nvram-total-size", nvram, 4, 1)

    add_prop(find("arm-io", "gpio"), "role", "AP", 3, 3)
    for node in find("arm-io"):
        own = props(node) if isinstance(node, list) else {}
        for signal in ("iic_sda", "iic_scl"):
            if f"function-{signal}" in own:
                add_prop(node, f"gpio-{signal}", encode(decode(own[f"function-{signal}"])[8:16] + b"AP\0\0"), 12, 0)

    mapper = find("arm-io", "dart-jpeg", "mapper-jpeg")
    mapping = props(mapper)["dead-mappings"]                    # 32 位的（地址, 长度）→ 64 位
    add_prop(mapper, "dead-mappings", encode(struct.pack("<QQ", mapping & 0xffffffff, mapping >> 32)), 16, 6)


class Platform(DeviceTreeStep):
    id = "dt.platform"
    versions = ("ios14",)              # 之后的系统要的更多，见 system/<系统>/dt/platform.py
    note = "内存范围、GPIO、DART、NVRAM"

    def edit(self, ctx, tree):
        configure(tree, ctx.t["device"]["memory"])
