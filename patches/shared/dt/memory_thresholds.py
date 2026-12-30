"""可用内存的 jetsam 水位线全部设成 0，照 macOS：不因为可用内存少就杀进程（设备树 /defaults，内核自己会读）。

iPadOS 内核开机时按内存的百分比算水位线（memorystatus_init），可用页一低于它就按档位杀进程，不看交换区还剩多少：2 GB 的
iPad mini 4 上开着 YouTube 时一秒内杀了两百多个后台服务，交换区只用了一百多 MB。Mac 的内核没有这一步。
内存真的不够时怎么办，见 kc.macos_memory。idle_snapshot：结束空闲档的进程时也留下 JetsamEvent 记录，同 macOS。
"""
from patches.lib.devicetree import DeviceTreeStep, add_prop, find_node_by_path, props

# 内核读 8 字节、允许更短，这里和同一节点里别的数值一样写 4 字节
THRESHOLDS = {"kern.jetsam_pressure_threshold": 0, "kern.jetsam_critical_threshold": 0, "kern.jetsam_idle_offset": 0,
              "kern.jetsam_idle_snapshot": 1}


class MemoryThresholds(DeviceTreeStep):
    id = "dt.memory_thresholds"
    feature = "macos"
    versions = ("macos12",)
    note = "不按可用内存杀进程（照 macOS）"

    def edit(self, ctx, tree):
        node = find_node_by_path(tree, ["defaults"])
        if node is None or set(THRESHOLDS) & set(props(node)):
            raise ValueError("DeviceTree 里没有 /defaults，或已经有 jetsam 水位线")
        for name, value in THRESHOLDS.items():
            add_prop(node, name, value)
