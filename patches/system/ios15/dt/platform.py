"""15 起内核还要的设备树属性：NVRAM 分区大小、SEPROM 的崩溃缓冲。"""
from patches.lib.devicetree import add_prop, find_node_by_path, props
from patches.shared.dt import platform

# AppleSEPManager 按 rom-panic-bytes / 8 建 SEPROMPanicBuffer，0 会触发 "REQUIRE fail: length > 0"。
# J96 出厂是 48；A7 的 SEPROM 是否写这么多没验证
SEP_ROM_PANIC_BYTES = 48


class Platform(platform.Platform):
    id = "dt.platform"
    versions = ()

    def edit(self, ctx, tree):
        super().edit(ctx, tree)
        chosen = find_node_by_path(tree, ["chosen"])
        # 没有 nvram-bank-size，xnu 不装 NVRAM 处理对象，随后空指针；处理对象按它拷贝，不能超过 proxy 的大小
        add_prop(chosen, "nvram-bank-size", props(chosen)["nvram-total-size"], 4, 1)
        add_prop(find_node_by_path(tree, ["arm-io", "sep", "iop-sep-nub"]), "rom-panic-bytes", SEP_ROM_PANIC_BYTES, 4, 1)
