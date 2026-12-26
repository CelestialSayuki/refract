"""S8000 设备树编解码、节点读取与板型核对。"""
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

from core.context import REPO
from patches.lib.devicetree import find_node_by_path


def _codec(name):
    # unittest discover -s core 会先找到 core/tools.py。按绝对路径加载仓库自带的两个工具。
    spec = spec_from_file_location(name, Path(REPO) / "tools" / f"{name}.py")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


parse = _codec("devicetree_parse").parse
_writer = _codec("devicetree_repack")
repack = _writer.repack
process_bytes = _writer.process_bytes


def properties(tree, path):
    node = find_node_by_path(tree, path.split("/"))
    if not node:
        raise ValueError(f"设备树缺少 {path}")
    return {v["name"]: v.get("value") for v in node if isinstance(v, dict)}


def compatibles(node):
    return node["compatible"].replace(r"\x00", "\0").split("\0")


def check_device(tree, device):
    """N66AP 和 N66mAP 共用产品型号，另核对板型和片上总线。"""
    root = {v["name"]: v.get("value") for v in tree if isinstance(v, dict)}
    model = device["model"].upper()
    if root.get("model") != device["product"] or compatibles(root)[0] != model:
        raise ValueError(f"需要原机 {model} 设备树")
    bus = "arm-io," + device["soc"]
    if bus not in compatibles(properties(tree, "arm-io")):
        raise ValueError(f"{model} 设备树缺少 {bus}")
