"""不认磁性保护套：从设备树 /buttons 的 button-names 里去掉两个霍尔传感器（halleffect、halleffect1）。

AppleM68Buttons 把"保护套合着"报成一个一直按住的键。iPadOS 靠它锁屏；macOS 没有对应动作，只当作有人按着键：每 85 ms
重复一次，刚睡下就被叫醒，合着保护套反而睡不了（iPad mini 4 上实测，一晚 102 次入睡有 79 次撑不过 2 秒）。
驱动只看 button-names：名单里有几个就建几个中断，第几个名字用第几个中断。传感器排在最后，截掉它们，前面的
电源、Home、音量键序号不变。

这只去掉假按键：睡着以后开合保护套，电源管理芯片（AppleD2207PMU 的 gpio11、gpio13）仍会叫醒，由 kc.timer_wake_dark
（同一个开关）保持黑屏，约 45 秒后接着睡。睡眠用的中断掩码本来就挡着这两个引脚；用 gpio-quiesce-defaults 清掉引脚配置的
第 4 位也挡不住（都在上机时试过）。
"""
from patches.lib.devicetree import DeviceTreeStep, add_prop, decode, find_node_by_path, props

SENSORS = ("halleffect", "halleffect1")


class SmartCover(DeviceTreeStep):
    id = "dt.smart_cover"
    feature = "macos"
    settings = {"kernel_ignore_cover": False}
    switch = "kernel_ignore_cover"
    note = "不认磁性保护套：合上不再当作一直按着键，不妨碍睡眠"

    def edit(self, ctx, tree):
        node = find_node_by_path(tree, ["buttons"])
        names = decode(props(node or []).get("button-names", "")).decode().rstrip("\0").split("\0")
        kept = [name for name in names if name not in SENSORS]
        # 传感器必须在最后，否则后面的键会用错中断；电源键和 Home 键必须还在
        if kept == names or kept != names[:len(kept)] or not {"hold", "menu"} <= set(kept):
            raise ValueError(f"/buttons 的 button-names 不认识：{names}")
        add_prop(node, "button-names", "".join(name + "\\x00" for name in kept), sum(len(name) + 1 for name in kept))
        return {"kept": kept}
