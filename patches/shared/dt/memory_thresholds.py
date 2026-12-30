"""内存紧张时先换出、少杀进程：把 jetsam 的可用页数水位线调低（设备树 /defaults，内核自己会读）。

iPadOS 内核开机时按内存的百分比算水位线（memorystatus_init）：critical 5%，空闲进程再加 idle offset 5%。可用页
（空闲 + 文件缓存）一低于它就按档位杀进程，不看交换区还剩多少；Mac 的内核没有这一步。kc.swap_first 只管压缩器那条路，
这条管不到：2 GB 的 iPad mini 4 上开着 YouTube 时一秒内杀了两百多个后台服务，交换区只用了一百多 MB。
这里改成 2% 和 1%（约 41 MB、20 MB）：平时由 pageout 和交换区去腾，真的腾不出来时仍由 jetsam 兜底，不会卡死。
默认关，由机型在 ports/ 里开：2 GB 的开；内存更大的没试过，不写就是苹果原值。
critical 由 critical ÷ delta（整数除法）× delta 算出，所以两个一起改。
"""
from patches.lib.devicetree import DeviceTreeStep, add_prop, find_node_by_path, props

# 名字 → 百分比；内核读 8 字节、允许更短，这里和同一节点里别的数值一样写 4 字节
THRESHOLDS = {"kern.jetsam_delta": 2, "kern.jetsam_critical_threshold": 2, "kern.jetsam_idle_offset": 1}


class MemoryThresholds(DeviceTreeStep):
    id = "dt.memory_thresholds"
    feature = "macos"
    versions = ("macos12",)
    settings = {"kernel_low_jetsam": False}
    switch = "kernel_low_jetsam"
    note = "可用内存的 jetsam 水位线 5% → 2%，先换出再杀进程"

    def edit(self, ctx, tree):
        node = find_node_by_path(tree, ["defaults"])
        if node is None or set(THRESHOLDS) & set(props(node)):
            raise ValueError("DeviceTree 里没有 /defaults，或已经有 jetsam 水位线")
        for name, value in THRESHOLDS.items():
            add_prop(node, name, value)
