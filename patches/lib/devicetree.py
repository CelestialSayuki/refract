"""设备树 jsonc（devicetree 工具导出的节点列表）读取与改写。"""
import codecs
import json
import re

from core.patch import Patch
from core.tools import run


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


def walk(node: list):
    """节点和它下面的全部节点。"""
    yield node
    for child in node:
        if isinstance(child, list):
            yield from walk(child)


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


def collect_phandles(items: list, out: list):
    for item in items:
        if isinstance(item, list):
            collect_phandles(item, out)
        elif isinstance(item, dict) and item.get("name") == "AAPL,phandle":
            out.append(item.get("value", 0))


def decode(value: str) -> bytes:
    """jsonc 里按字符串写的二进制属性 → 字节。"""
    return codecs.escape_decode(value.replace("\\\\", "\\").encode("latin1"))[0]


def encode(raw: bytes) -> str:
    return "".join(f"\\x{byte:02x}" for byte in raw)


def set_compatible(node: list, *names):
    value = "".join(name + "\0" for name in names)
    add_prop(node, "compatible", value, len(value), 4 if len(names) > 1 else 3)


class DeviceTreeStep(Patch):
    """设备树步骤：实现 edit，改 tree（根节点），可以返回要记进报告的内容。"""
    layer = "dt"
    requires = ("dt.base",)

    def edit(self, ctx, tree):
        raise NotImplementedError(f"{self.id} 未实现 edit")

    def apply(self, ctx, art=None):
        source = ctx.wk("DeviceTree.jsonc")
        document = load_jsonc(source)
        ctx.patch_reports[self.id] = self.edit(ctx, document["device-tree"]) or {}
        return write(ctx, document, f"DeviceTree.{self.id.partition('.')[2]}.raw")


def write(ctx, document, name):
    """存回工作目录的 DeviceTree.jsonc 并打包成 name，返回二进制路径。"""
    source, output = ctx.wk("DeviceTree.jsonc"), ctx.wk(name)
    with open(source, "w", encoding="utf-8") as stream:
        stream.write(json.dumps(document, ensure_ascii=False, indent=2) + "\n")
    run([ctx.tool("devicetree-repack"), source, output])
    return output
