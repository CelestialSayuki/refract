"""/product 加 product-soc-name、/cpus 加核心数：让"关于本机"显示 Apple A8X 和 3 核。

AppleSystemInfo 的 ASI_GetCurrentCPUDescriptionWithFormat 取 MobileGestalt marketing-soc-name，
MG 读 IODeviceTree:/product 的 product-soc-name（Mac 机型 DT 才有），缺了显示"未知"。
SPPlatformReporter 的核心数读 IODeviceTree:/cpus 的 p-core-count / e-core-count，缺了算 0。
内核也按 product-soc-name 生成 machdep.cpu.brand_string（原来是 "Apple processor"）。
SPMemoryReporter（系统信息→内存）的类型读 IODeviceTree:/chosen 的 dram-type（C 串，Apple Silicon 是 "LPDDR4X" 之类），
iPad 的 DT 没有，显示"未知"；A8X 是 2GB LPDDR3。
"""
from patches.lib.devicetree import DeviceTreeStep, add_prop, find_node_by_path

SOC_NAME = "Apple A8X"
P_CORES, E_CORES = 3, 0
DRAM_TYPE = "LPDDR3"


class SocIdentity(DeviceTreeStep):
    id = "dt.soc_identity"
    feature = "macos"
    requires = ("dt.backlight_force_control",)
    note = "DT 补 product-soc-name、核心数、内存类型（关于本机显示 Apple A8X、LPDDR3）"

    def edit(self, ctx, tree):
        product = find_node_by_path(tree, ["product"])
        cpus = find_node_by_path(tree, ["cpus"])
        chosen = find_node_by_path(tree, ["chosen"])
        if product is None or cpus is None or chosen is None:
            raise ValueError("DeviceTree 缺少 /product、/cpus 或 /chosen")
        add_prop(product, "product-soc-name", SOC_NAME, len(SOC_NAME) + 1, 3)
        add_prop(cpus, "p-core-count", P_CORES, 4, 1)
        add_prop(cpus, "e-core-count", E_CORES, 4, 1)
        add_prop(chosen, "dram-type", DRAM_TYPE, len(DRAM_TYPE) + 1, 3)
