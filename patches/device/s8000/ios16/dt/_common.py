"""各 DT 步骤从上一阶段二进制读取，同步更新用于检查的 JSONC。"""
import json
from pathlib import Path

from core import log
from patches.device.s8000.impl.dt.dt_patch import check_device, parse, repack


def edit(ctx, art, name, change, verify=None):
    """回读后默认要求 change 幂等，也可提供只读的 verify。"""
    try:
        raw = Path(art).read_bytes()
        doc = parse(raw)
        check_device(doc["device-tree"], ctx.t["device"])
        if repack(doc) != raw:
            raise ValueError("原始设备树不能无损回打")
        report = change(doc["device-tree"])
        result = repack(doc)
        decoded = parse(result)
        tree = decoded["device-tree"]
        if verify is not None:
            verify(tree)
        elif change(tree):
            raise ValueError("属性读回不完整")
    except (KeyError, ValueError) as exc:
        log.die(f"设备树 {name} 适配失败：{exc}")
    output = Path(ctx.wk(f"DeviceTree.{name}.raw"))
    output.write_bytes(result)
    Path(ctx.wk("DeviceTree.jsonc")).write_text(json.dumps(decoded, ensure_ascii=False, indent=2) + "\n")
    return str(output), report
