"""12 的 iBoot 不会填、14 起内核要的设备树属性：内存范围、NVRAM、GPIO、JPEG DART。"""
import struct

from patches.lib.devicetree import DeviceTreeStep, add_prop, decode, encode, find_node_by_path, props

# 15 起 AppleSEPManager 按 rom-panic-bytes / 8 建 SEPROMPanicBuffer，0 会触发 "REQUIRE fail: length > 0"。
# J96 出厂是 48；A7 的 SEPROM 是否写这么多没验证
SEP_ROM_PANIC_BYTES = 48


def configure(root, memory, version):
    find = lambda *path: find_node_by_path(root, list(path))
    chosen = find("chosen")
    nvram = next(p["length"] for p in chosen if isinstance(p, dict) and p["name"] == "nvram-proxy-data")
    add_prop(chosen, "dram-base", memory["base"], 8, 1)
    add_prop(chosen, "dram-size", memory["size"], 8, 1)
    add_prop(chosen, "nvram-total-size", nvram, 4, 1)
    if version >= 15:
        # 没有 nvram-bank-size，xnu 不装 NVRAM 处理对象，随后空指针；处理对象按它拷贝，不能超过 proxy 的大小
        add_prop(chosen, "nvram-bank-size", nvram, 4, 1)
        add_prop(find("arm-io", "sep", "iop-sep-nub"), "rom-panic-bytes", SEP_ROM_PANIC_BYTES, 4, 1)
    if version >= 16:
        add_prop(chosen, "nvram-bank-count", 1, 4, 1)
        add_prop(chosen, "nvram-current-bank", 0, 4, 1)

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
    versions = ("ios14", "ios15", "ios16")
    note = "内存范围、GPIO、DART、NVRAM"

    def edit(self, ctx, tree):
        configure(tree, ctx.t["device"]["memory"], int(ctx.t["version"][3:]))
