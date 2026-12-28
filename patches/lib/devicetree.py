"""设备树：二进制和节点列表互转，读取与改写。

节点 = [属性 {name, length, flags, value}…, 子节点…]。value 是整数或字符串：文字原样写，其余字节写成 \\xNN；长度 0 的没有 value。
"""
import codecs
import json
from pathlib import Path
import re
import struct

from core.patch import Patch

ESCAPED = [chr(b) if 0x20 <= b < 0x7f and b != 0x5c else f"\\x{b:02x}" for b in range(256)]
INTEGERS = {1: "<B", 2: "<H", 4: "<I", 8: "<q"}


def _value(name, data):
    """1、2 字节和 # 开头的是整数；4、8 字节的看着不像文字才算整数。"""
    size, text = len(data), data.rstrip(b"\0")
    plain = re.fullmatch(rb"[ -~]*", text)
    if size not in INTEGERS:
        integer = False
    elif size < 4 or name.startswith("#"):
        integer = True
    elif plain and len(text) >= size - 1:
        integer = False
    else:
        function = name.startswith("function-") and re.fullmatch(rb"[ -~]{4}", data[4:])
        integer = not function and sum(0x20 <= b < 0x7f for b in data) < 0.75 * size
    if integer:
        return struct.unpack(INTEGERS[size], data)[0]
    return "".join(ESCAPED[b] for b in (text if plain else data))


def parse(data):
    """设备树二进制 → {"device-tree": 根节点}。"""
    def node(at):
        properties, children = struct.unpack_from("<II", data, at)
        at, items = at + 8, []
        for _ in range(properties):
            name, length, flags = struct.unpack_from("<32sHH", data, at)
            item = {"name": name.split(b"\0", 1)[0].decode(), "length": length, "flags": flags}
            if length:
                item["value"] = _value(item["name"], data[at + 36:at + 36 + length])
            items.append(item)
            at += 36 + (length + 3 & ~3)
        for _ in range(children):
            child, at = node(at)
            items.append(child)
        return items, at

    root, end = node(0)
    if end != len(data):
        raise ValueError(f"设备树应有 {end:#x} 字节，实际 {len(data):#x}")
    return {node_name(root): root}


def pack(node):
    """节点 → 二进制。value 比 length 短就补零，长就截断。"""
    items = [item for item in node if isinstance(item, dict)]
    children = [item for item in node if isinstance(item, list)]
    out = [struct.pack("<II", len(items), len(children))]
    for item in items:
        length, value = item["length"], item.get("value", "")
        if isinstance(value, int):
            raw = (value & (1 << 8 * length) - 1).to_bytes(length, "little")
        else:
            raw = re.sub(rb"\\x([0-9a-fA-F]{2})", lambda m: bytes.fromhex(m[1].decode()), value.encode())[:length]
        out.append(struct.pack("<32sHH", item["name"].encode(), length, item["flags"]) + raw.ljust(length + 3 & ~3, b"\0"))
    return b"".join(out + [pack(child) for child in children])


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


def add_prop(node_list: list, name: str, val, length: int = 4):
    for item in node_list:
        if isinstance(item, dict) and item.get("name") == name:
            item["value"] = val
            item["length"] = length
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
        {"name": name, "length": length, "flags": 0, "value": val},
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
    add_prop(node, "compatible", value, len(value))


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
    Path(output).write_bytes(pack(document["device-tree"]))
    return output
