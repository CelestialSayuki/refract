"""/product 加 product-soc-name、/cpus 加核心数、/chosen 加内存类型：让"关于本机"显示 Apple A7、2 核、LPDDR3。"""
from patches.lib.devicetree import DeviceTreeStep, add_prop, find_node_by_path

SOC_NAME = "Apple A7"
P_CORES, E_CORES = 2, 0
DRAM_TYPE = "LPDDR3"


class SocIdentity(DeviceTreeStep):
    id = "dt.soc_identity"
    feature = "macos"
    note = "DT 补 product-soc-name、核心数、内存类型（关于本机显示 Apple A7、2 核、LPDDR3）"

    def edit(self, ctx, tree):
        product, cpus, chosen = (find_node_by_path(tree, [name]) for name in ("product", "cpus", "chosen"))
        if product is None or cpus is None or chosen is None:
            raise ValueError("DeviceTree 缺少 /product、/cpus 或 /chosen")
        add_prop(product, "product-soc-name", SOC_NAME, len(SOC_NAME) + 1)
        add_prop(cpus, "p-core-count", P_CORES, 4)
        add_prop(cpus, "e-core-count", E_CORES, 4)
        add_prop(chosen, "dram-type", DRAM_TYPE, len(DRAM_TYPE) + 1)
