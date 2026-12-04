"""dt 层共用：读写工作目录里的 DeviceTree.jsonc 并重新打包。"""
import json
from pathlib import Path

from core.tools import run
from patches.n56.shared.impl.dt.dt_patch import load_jsonc


def edit(ctx, name, change):
    source = Path(ctx.wk("DeviceTree.jsonc"))
    tree = load_jsonc(source)
    report = change(tree)
    source.write_text(json.dumps(tree, ensure_ascii=False, indent=2) + "\n")
    output = ctx.wk(f"DeviceTree.{name}.raw")
    run([ctx.tool("devicetree-repack"), str(source), output])
    return output, report
