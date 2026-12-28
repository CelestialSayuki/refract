"""设备树 jsonc（devicetree 工具导出的节点列表）读取与改写。"""
import json
import re


def load_jsonc(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        content = f.read()
    content = re.sub(r",(\s*[}\]])", r"\1", content)
    return json.loads(content)


def node_name(node_list: list) -> str:
    for item in node_list:
        if isinstance(item, dict) and item.get("name") == "name":
            return item.get("value", "")
    return ""


def find_node_by_path(items: list, parts: list):
    if not parts:
        return items
    target = parts[0]
    for item in items:
        if isinstance(item, list) and node_name(item) == target:
            return find_node_by_path(item, parts[1:])
    return None


def props(node: list):
    """节点自己的属性 {名字: 值}。"""
    return {item["name"]: item.get("value") for item in node if isinstance(item, dict)}


def find_top_node(items: list, name: str):
    for item in items:
        if isinstance(item, list) and node_name(item) == name:
            return item
    return None


def add_prop(node_list: list, name: str, val, length: int = 4, disp: int = 1):
    for item in node_list:
        if isinstance(item, dict) and item.get("name") == name:
            item["value"] = val
            item["length"] = length
            item["disp"] = disp
            return
    # Insert before sub-nodes
    insert_idx = 0
    for idx, item in enumerate(node_list):
        if isinstance(item, dict):
            insert_idx = idx + 1
        else:
            break
    node_list.insert(
        insert_idx,
        {"name": name, "length": length, "flags": 0, "disp": disp, "value": val},
    )


def remove_prop(node_list: list, name: str) -> bool:
    for item in list(node_list):
        if isinstance(item, dict) and item.get("name") == name:
            node_list.remove(item)
            return True
    return False


def collect_phandles(items: list, out: list):
    for item in items:
        if isinstance(item, list):
            collect_phandles(item, out)
        elif isinstance(item, dict) and item.get("name") == "AAPL,phandle":
            out.append(item.get("value", 0))


def edit(ctx, name, change):
    """改工作目录里的 DeviceTree.jsonc（change 收树，返回报告）并重新打包，返回 (二进制路径, 报告)。"""
    from core.tools import run
    source = ctx.wk("DeviceTree.jsonc")
    tree = load_jsonc(source)
    report = change(tree)
    with open(source, "w", encoding="utf-8") as stream:
        stream.write(json.dumps(tree, ensure_ascii=False, indent=2) + "\n")
    output = ctx.wk(f"DeviceTree.{name}.raw")
    run([ctx.tool("devicetree-repack"), source, output])
    return output, report
