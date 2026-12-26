"""N66AP 的启动平台信息和 PCIe 桥接。"""
from patches.device.s8000.models.n66 import BRIDGES, WLAN
from patches.lib.devicetree import add_prop, find_node_by_path
from .dt_patch import compatibles, properties


def chosen_defaults(tree, memory, *, xnu22=False):
    """沿用 N56 的 /chosen 初值。iBEC 仍可在交接时更新这些数值。"""
    chosen = find_node_by_path(tree, ["chosen"])
    if not chosen:
        raise ValueError("缺少 /chosen")
    fields = [p for p in chosen if isinstance(p, dict)]
    props = {p["name"]: p for p in fields}
    if len(props) != len(fields):
        raise ValueError("/chosen 属性重复")
    proxy = props.get("nvram-proxy-data")
    if not proxy or not proxy["length"]:
        raise ValueError("缺少 NVRAM 代理缓冲区")
    size = proxy["length"]
    # 仿照 N56，用代理区长度作为单个 bank 的初值，不推断闪存的物理布局。
    defaults = {
        "dram-base": (memory["base"], 8),
        "dram-size": (memory["size"], 8),
        "nvram-total-size": (size, 4),
        "nvram-bank-size": (size, 4),
    }
    if xnu22:
        defaults.update({"nvram-bank-count": (1, 4), "nvram-current-bank": (0, 4)})
    updates = {}
    for name, (value, width) in defaults.items():
        prop = props.get(name)
        if prop is not None:
            if prop["length"] != width or prop["value"] not in (0, value):
                raise ValueError(f"/chosen/{name} 与 N66AP 初始布局冲突")
            if prop["value"] == value:
                continue
        updates[name] = value
    for name, value in updates.items():
        add_prop(chosen, name, value, defaults[name][1], 1)
    return updates


def pcie_updates(tree, *, wifi=True):
    """先核对整条总线，再列出缺少的属性。保留原机电气参数和下游设备型号。"""
    if "apcie,s8000" not in compatibles(properties(tree, "arm-io/apcie")):
        raise ValueError("不是 S8000 PCIe 控制器")
    updates = []
    for port, endpoint in enumerate(BRIDGES):
        path = f"arm-io/apcie/pci-bridge{port}"
        bridge = properties(tree, path)
        child = f"{path}/{endpoint}"
        device = properties(tree, child)
        if bridge.get("apcie-port") != port or device.get("device_type") != "pcie-device":
            raise ValueError(f"{path} 端口或下游设备不符")
        if ("nvme-mode" in bridge) != (port == 0):
            raise ValueError(f"{path} NVMe 配置不符")
        if "compatible" not in bridge:
            updates.append((path, "compatible", "apcie-bridge", len("apcie-bridge") + 1, 3))
        elif "apcie-bridge" not in compatibles(bridge):
            raise ValueError(f"{path} 已有不同的 compatible")
        if wifi and endpoint == "wlan":
            if "compatible" not in device or WLAN not in compatibles(device):
                raise ValueError(f"{child} 与 N66AP 的 WLAN 型号不符")
            # 20H392 的桥和板载 WLAN 设备各有一个零长度属性，NVMe 桥没有。
            for location in (path, child):
                node = find_node_by_path(tree, location.split("/"))
                flags = [(p["length"], p["value"]) for p in node
                         if isinstance(p, dict) and p["name"] == "built-in"]
                if not flags:
                    updates.append((location, "built-in", "", 0, 0))
                elif flags != [(0, "")]:
                    raise ValueError(f"{location} 的 built-in 重复或格式不符")
    return updates


def configure_pcie(tree, *, wifi=True):
    updates = pcie_updates(tree, wifi=wifi)
    for path, name, value, length, disp in updates:
        add_prop(find_node_by_path(tree, path.split("/")), name, value, length, disp)
    return [f"{path}/{name}" for path, name, *_ in updates]
